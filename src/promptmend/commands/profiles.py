"""`profiles list` and `profiles new`, over prompt_builder's user profiles and
profile_service.py."""

from __future__ import annotations

import typer

from .. import profile_service, settings_service
from ..prompt_builder import PROFILES, user_profiles, user_profiles_dir
from . import common
from .common import guard

app = typer.Typer(
    name="profiles",
    no_args_is_help=True,
    add_completion=False,
    help="List the rewrite profiles, the built-in ones and yours, or create one.",
)


@app.command("list")
@guard
def profiles_list() -> None:
    """The built-in profiles and the ones in your profile folder, and which the triggers use."""
    layers, settings = settings_service.load_layers()
    common.show_findings(layers)
    typer.echo(f"PROMPT_PROFILE: {settings.profile}")
    typer.echo(f"PROMPT_PRO_PROFILE: {settings.pro_profile or '(empty: PROMPT_PROFILE)'}")
    typer.echo(f"PROMPT_LOCAL_PROFILE: {settings.local_profile or '(empty: PROMPT_PROFILE)'}")
    typer.echo("Built in:")
    for name in PROFILES:
        typer.echo(f"  {name}")
    typer.echo(f"Yours, in {user_profiles_dir()}:")
    found = user_profiles(settings.profile_overrides)
    if not found:
        typer.echo("  (none)")
    for profile in found:
        typer.echo(f"  {profile.name}: {profile.status}")


@app.command("new")
@guard
def profiles_new(
    name: str = typer.Argument(
        ..., help="Lower-case letters, digits, - and _, e.g. my-style", show_default=False
    ),
    source: str = typer.Option(
        "default", "--from", help=f"The built-in profile to copy: {' or '.join(PROFILES)}"
    ),
) -> None:
    """Copy a built-in profile into your profile folder, to edit there. A file that exists is
    never overwritten."""
    path = profile_service.create_profile(name, source)
    typer.echo(f"Created {path}, a copy of {source}.")
    typer.echo(
        f"Edit it, then use it: `promptmend config set PROMPT_PROFILE {name}` "
        "(PROMPT_LOCAL_PROFILE for local models)"
    )
