"""
Authors: Jacob Wills-Brennan, Belqis Wahidi

Creates the demo accounts, and optionally some sample conversations, so the app can be tried
right away.

Run with:  python -m app.seed                      (demo accounts only; safe to run again)
           python -m app.seed --sample-data        (also sends sample chats through the real AI)
           python -m app.seed --sample-data-once   (sample chats only if there are none yet;
                                                    used by docker compose on every start)

Passwords come from DEMO_CUSTOMER_PASSWORD, DEMO_AGENT_PASSWORD, and DEMO_LEAD_PASSWORD when
set. The defaults below are for local development only; production refuses to start with them.
"""

import argparse
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.models import User
from app.schemas import normalize_email

AGENT_QUEUES = ["general", "orders", "returns", "products"]
ALL_QUEUES = ["general", "orders", "returns", "products", "accounts"]

# email, role, display name, queues, password env var, development default
DEMO_USERS = (
    (
        "customer@timberwickexample.com",
        "customer",
        "Alex Rivera",
        [],
        "DEMO_CUSTOMER_PASSWORD",
        "customer-demo-pass",
    ),
    (
        "sam@timberwickexample.com",
        "customer",
        "Sam Patel",
        [],
        "DEMO_CUSTOMER_PASSWORD",
        "customer-demo-pass",
    ),
    (
        "agent@timberwickexample.com",
        "agent",
        "Riley Chen",
        AGENT_QUEUES,
        "DEMO_AGENT_PASSWORD",
        "agent-demo-pass",
    ),
    (
        "lead@timberwickexample.com",
        "admin",
        "Jordan Brooks",
        ALL_QUEUES,
        "DEMO_LEAD_PASSWORD",
        "lead-demo-pass",
    ),
)

SAMPLE_CHATS = (
    ("customer@timberwickexample.com", ["How long do refunds take?"], "helpful"),
    ("customer@timberwickexample.com", ["Where is my order?"], "helpful"),
    ("customer@timberwickexample.com", ["Do you price match?", "great, thanks"], None),
    ("sam@timberwickexample.com", ["What size backpack do I need?"], "helpful"),
    ("sam@timberwickexample.com", ["Do you sell kayaks?"], None),
    ("sam@timberwickexample.com", ["I need to update the email address on my account"], None),
    ("customer@timberwickexample.com", ["Can I return a jacket I wore once?"], "not_helpful"),
    ("sam@timberwickexample.com", ["My new tent pole snapped on the first trip"], "helpful"),
)


def seed_demo_users(session: Session) -> list[tuple[str, str]]:
    """Create missing demo users and fill in 1.0 fields on users from older releases."""
    created = []
    for raw_email, role, name, queues, env_name, default_password in DEMO_USERS:
        email = normalize_email(raw_email)
        user = session.scalar(select(User).where(User.email == email))
        if user is not None:
            # Accounts created by the Alpha have no name or queues yet.
            user.display_name = user.display_name or name
            if user.role in ("agent", "admin") and not user.queues:
                user.queues = queues
            continue
        password = os.getenv(env_name, default_password)
        session.add(
            User(
                email=email,
                role=role,
                display_name=name,
                queues=queues,
                password_hash=hash_password(password),
            )
        )
        created.append((email, password))
    session.commit()
    return created


def seed_sample_conversations(app) -> int:
    """Send sample chats through the real chat service so the dashboard has data."""
    from app.conversations import ConversationService
    from app.models import Feedback

    state = app.state
    count = 0
    with state.session_factory() as session:
        service = ConversationService(session, state.orchestrator, crm=state.crm)
        for email, messages, rating in SAMPLE_CHATS:
            user = session.scalar(select(User).where(User.email == email))
            conversation_id = None
            result = None
            for text in messages:
                result = service.send_message(user, text, conversation_id)
                conversation_id = result.conversation_id
            if rating and result and not result.escalated:
                session.add(
                    Feedback(message_id=result.message_id, customer_id=user.id, rating=rating)
                )
                session.commit()
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Create Timberwick Support demo data.")
    samples = parser.add_mutually_exclusive_group()
    samples.add_argument(
        "--sample-data", action="store_true", help="also create sample conversations"
    )
    samples.add_argument(
        "--sample-data-once",
        action="store_true",
        help="create sample conversations only if the database has no conversations yet",
    )
    args = parser.parse_args()

    from app.main import create_app  # creates or migrates the database

    app = create_app()
    with app.state.session_factory() as session:
        created = seed_demo_users(session)

    if not created:
        print("Demo users already exist.")
    for email, password in created:
        print(f"Created {email} with password {password}")

    if args.sample_data_once:
        from app.models import Conversation

        with app.state.session_factory() as session:
            has_conversations = session.scalar(select(Conversation.id).limit(1)) is not None
        args.sample_data = not has_conversations
    if args.sample_data:
        print(f"Created {seed_sample_conversations(app)} sample conversations.")
    app.state.ai_executor.shutdown(wait=False)
    app.state.engine.dispose()


if __name__ == "__main__":
    main()
