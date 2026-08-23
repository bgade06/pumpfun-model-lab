"""One-time operator command that creates an owner and prints one API key."""

import argparse
import asyncio
from uuid import uuid4

from sqlalchemy import select

from pumpfun_intelligence.auth.service import api_key_digest, generate_api_key
from pumpfun_intelligence.config import get_settings
from pumpfun_intelligence.db.models import ApiKey, User, Workspace, WorkspaceMembership
from pumpfun_intelligence.db.session import Database


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--workspace-slug", required=True)
    parser.add_argument("--workspace-name", required=True)
    parser.add_argument("--key-name", default="bootstrap")
    return parser.parse_args()


async def bootstrap(arguments: argparse.Namespace) -> str:
    database = Database(get_settings())
    plaintext = generate_api_key()
    try:
        async with database.sessions() as session:
            user = await session.scalar(
                select(User).where(User.email == arguments.email.strip().lower())
            )
            if user is None:
                user = User(
                    id=uuid4(),
                    email=arguments.email.strip().lower(),
                    display_name=" ".join(arguments.display_name.split()),
                    is_active=True,
                )
                session.add(user)
                await session.flush()
            workspace = await session.scalar(
                select(Workspace).where(Workspace.slug == arguments.workspace_slug)
            )
            if workspace is None:
                workspace = Workspace(
                    id=uuid4(),
                    slug=arguments.workspace_slug,
                    name=" ".join(arguments.workspace_name.split()),
                )
                session.add(workspace)
                await session.flush()
            membership = await session.get(
                WorkspaceMembership,
                (workspace.id, user.id),
            )
            if membership is None:
                session.add(
                    WorkspaceMembership(
                        workspace_id=workspace.id,
                        user_id=user.id,
                        role="owner",
                    )
                )
            session.add(
                ApiKey(
                    id=uuid4(),
                    user_id=user.id,
                    name=arguments.key_name,
                    key_prefix=plaintext[:16],
                    key_hash=api_key_digest(plaintext),
                )
            )
            await session.commit()
            return f"workspace_id={workspace.id}\napi_key={plaintext}"
    finally:
        await database.close()


def run() -> None:
    print(asyncio.run(bootstrap(_arguments())))
