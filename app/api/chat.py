from flask import current_app
from flask_smorest import Blueprint, abort
from marshmallow import EXCLUDE, Schema, fields, validate

from ..security import auth, current_user
from ..services.chatbot import service

blp = Blueprint("chat", __name__, url_prefix="/api/v1/chat", description="Help chatbot (RAG over the platform guide + Gemini)")


class TurnSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    role = fields.Str(required=True, validate=validate.OneOf(["user", "assistant"]))
    text = fields.Str(required=True, validate=validate.Length(max=3000))


class ChatRequestSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    message = fields.Str(required=True, validate=validate.Length(min=1, max=1000))
    history = fields.List(fields.Nested(TurnSchema), load_default=list, validate=validate.Length(max=20))
    page = fields.Str(load_default="", validate=validate.Length(max=60))


class SourceSchema(Schema):
    title = fields.Str()
    source = fields.Str()
    ref = fields.Str()


class ChatResponseSchema(Schema):
    answer = fields.Str()
    mode = fields.Str()
    sources = fields.List(fields.Nested(SourceSchema))
    notice = fields.Str(allow_none=True)


class StartQuerySchema(Schema):
    class Meta:
        unknown = EXCLUDE

    page = fields.Str(load_default="")


class StartResponseSchema(Schema):
    greeting = fields.Str()
    mode = fields.Str()
    suggestions = fields.List(fields.Str())


def _suggestions(page):
    """Starter questions for the page the user is on (from knowledge/site/suggestions.json)."""
    import json
    import os

    path = os.path.join(current_app.config["CHATBOT_SITE_DIR"], "suggestions.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    base = "/" + (page or "").strip("/").split("/")[0] if page and page != "/" else "/"
    return data.get(base) or data.get("default", [])


@blp.route("/start", methods=["GET"])
@auth()
@blp.arguments(StartQuerySchema, location="query")
@blp.response(200, StartResponseSchema)
def start(args):
    """Greeting, starter questions for this page, and whether Gemini is connected."""
    return {"greeting": service.GREETING, "mode": "gemini" if current_app.config["GEMINI_API_KEY"] else "offline",
            "suggestions": _suggestions(args["page"])}


@blp.route("", methods=["POST"])
@auth()
@blp.arguments(ChatRequestSchema)
@blp.response(200, ChatResponseSchema)
def chat(data):
    """Ask the assistant. It answers from the platform guide (and any reference books) using Gemini."""
    user = current_user()
    cfg = current_app.config
    if not service.limiter.allow(f"chat:{user.id}", cfg["CHATBOT_RATE_PER_MIN"]):
        abort(429, message="You are sending messages too fast. Please wait a moment.")
    result = service.answer(data["message"], data["history"], data["page"], user.role, cfg, suggestions=_suggestions(data["page"]))
    return {"answer": result["answer"], "mode": result["mode"], "sources": result["sources"], "notice": result.get("notice")}
