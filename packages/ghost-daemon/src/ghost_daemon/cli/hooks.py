"""Git post-commit hook commands."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

hook_app = typer.Typer(help="Manage the Vantage git post-commit hook.")


@hook_app.command("install")
def hook_install(
    repo: Annotated[str, typer.Argument(help="Path to git repo (default: cwd)")] = "",
):
    """Install the Vantage post-commit hook in a git repository."""
    from ghost_daemon.watchers.git_hook import install, is_installed
    import os

    repo_path = Path(repo).resolve() if repo else Path(os.getcwd())
    if not (repo_path / ".git").exists():
        typer.echo(f"Not a git repository: {repo_path}", err=True)
        raise typer.Exit(1)

    if is_installed(repo_path):
        typer.echo(f"Hook already installed in {repo_path / '.git' / 'hooks' / 'post-commit'}")
        return

    hook_path = install(repo_path)
    typer.echo(f"Hook installed: {hook_path}")
    typer.echo("After each git commit, a draft commit report will be enqueued in 'vantage-ghost review'.")


@hook_app.command("status")
def hook_status(
    repo: Annotated[str, typer.Argument(help="Path to git repo (default: cwd)")] = "",
):
    """Check whether the Vantage post-commit hook is installed."""
    from ghost_daemon.watchers.git_hook import is_installed
    import os

    repo_path = Path(repo).resolve() if repo else Path(os.getcwd())
    installed = is_installed(repo_path)
    status = "installed" if installed else "not installed"
    typer.echo(f"Vantage post-commit hook: {status} ({repo_path})")


@hook_app.command("uninstall")
def hook_uninstall(
    repo: Annotated[str, typer.Argument(help="Path to git repo (default: cwd)")] = "",
):
    """Remove the Vantage post-commit hook from a git repository."""
    from ghost_daemon.watchers.git_hook import is_installed
    import os

    repo_path = Path(repo).resolve() if repo else Path(os.getcwd())
    hook_path = repo_path / ".git" / "hooks" / "post-commit"
    if not hook_path.exists():
        typer.echo("No post-commit hook found.")
        return
    if not is_installed(repo_path):
        typer.echo("The existing post-commit hook was not installed by Vantage — leaving it untouched.")
        return
    hook_path.unlink()
    typer.echo(f"Vantage post-commit hook removed from {hook_path}")
