"""Creating a user profile: the one service behind `profiles new` and the Profiles tab's New
button. Typer-free (tests/test_layering.py): a refusal is a settings_service.ServiceError.
Never on the trigger path."""

from __future__ import annotations

import contextlib
from pathlib import Path

from .config_files import lexists, make_private_dir
from .prompt_builder import PROFILE_NAME, PROFILES, user_profiles_dir
from .redaction import safe_repr
from .settings_service import ServiceError, refuse_key


def create_profile(name: str, source: str) -> Path:
    """Write a copy of the built-in ``source`` as the user profile ``name`` and give its path.
    Refused (ServiceError): a name the profile loader would not select, a built-in's name, and
    a file that is there already, which is never replaced."""
    refuse_key(name, "NAME")
    if name in PROFILES:
        raise ServiceError(f"{name} is a built-in profile; choose another name", usage=True)
    if not PROFILE_NAME.fullmatch(name):
        raise ServiceError(
            f"{safe_repr(name)} cannot be a profile name: use up to 64 lower-case letters, "
            "digits, - and _, starting with a letter or digit, and no Windows device name "
            "such as con",
            usage=True,
        )
    if source not in PROFILES:
        known = ", ".join(PROFILES)
        raise ServiceError(
            f"{safe_repr(source)} is no built-in profile. Choose from: {known}", usage=True
        )
    path = user_profiles_dir() / f"{name}.md"
    make_private_dir(path.parent)
    try:
        if lexists(path):  # a link to a missing file too, whatever "x" makes of one
            raise FileExistsError
        # Not write_atomic(), which replaces: of two creators at once only one gets the name.
        out = path.open("x", encoding="utf-8", newline="")
    except FileExistsError:
        raise ServiceError(f"{path} exists already; nothing was changed") from None
    try:
        with out:
            out.write(f"{PROFILES[source]}\n")
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise
    return path
