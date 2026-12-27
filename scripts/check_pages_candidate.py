"""Fail closed before packaging and again immediately before handing off to Pages."""
import os
import re

from managed_release_guard import git, is_managed_release


def check(env, cwd=None):
    sha = env.get("TESTED_SHA", "")
    if (env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_EVENT_NAME") not in {"push", "workflow_dispatch"}
            or env.get("GITHUB_RUN_ATTEMPT") != "1"):
        raise ValueError("Only fresh main runs can deploy")
    if (not re.fullmatch("[0-9a-f]{40}", sha) or env.get("GITHUB_SHA") != sha
            or git("rev-parse", "HEAD", cwd=cwd) != sha):
        raise ValueError("Tested SHA, trigger and checkout must match")
    if not is_managed_release(cwd):
        raise ValueError("Missing managed release trailer")
    tip = git("ls-remote", "--exit-code", "origin", "refs/heads/main", cwd=cwd)
    if tip != sha + "\trefs/heads/main":
        raise ValueError("main has advanced since validation")


if __name__ == "__main__":
    check(os.environ)
