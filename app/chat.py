from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import current_user, login_required

from app import db
from app.models import ChatMessage
from app.services.agents import run_agent

bp = Blueprint("chat", __name__)


@bp.route("/", methods=["GET", "POST"])
@login_required
def assistant():
    if request.method == "POST":
        message = request.form.get("message", "").strip()
        if not message or len(message) > 3000:
            return jsonify(error="Message must be between 1 and 3000 characters."), 400
        history_rows = (
            ChatMessage.query.filter_by(user_id=current_user.id)
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(12)
            .all()
        )
        history = [
            {"role": item.role, "content": item.content}
            for item in reversed(history_rows)
        ]
        agent_name, response, mode, warning = run_agent(current_user, message, history)
        db.session.add(ChatMessage(user_id=current_user.id, role="user", content=message))
        db.session.add(ChatMessage(user_id=current_user.id, role="assistant", content=response, agent_name=agent_name))
        db.session.commit()
        return jsonify(reply=response, agent=agent_name, mode=mode, warning=warning)
    messages = ChatMessage.query.filter_by(user_id=current_user.id).order_by(ChatMessage.created_at.desc()).limit(30).all()
    return render_template("chat.html", messages=list(reversed(messages)))


@bp.post("/clear")
@login_required
def clear_history():
    ChatMessage.query.filter_by(user_id=current_user.id).delete()
    db.session.commit()
    return {"cleared": True}
