from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

load_dotenv()

import client_config
import db

console = Console()


def show_menu(active_client: str | None) -> None:
    status = f"[bold green]{active_client}[/bold green]" if active_client else "[dim]None selected[/dim]"
    menu_text = (
        f"Active Candidate: {status}\n\n"
        "[bold cyan]1.[/bold cyan] Select / Validate Client Candidate\n"
        "[bold cyan]2.[/bold cyan] Setup / Test LinkedIn Login Session\n"
        "[bold cyan]3.[/bold cyan] Run LinkedIn Scraper\n"
        "[bold cyan]4.[/bold cyan] Send Outreach Emails\n"
        "[bold cyan]5.[/bold cyan] Check Replies (IMAP)\n"
        "[bold cyan]6.[/bold cyan] Send Threaded Follow-Ups\n"
        "[bold cyan]7.[/bold cyan] Generate Analytics Report\n"
        "[bold cyan]8.[/bold cyan] Run Full Pipeline for ALL Candidates (Batch Mode)\n"
        "[bold cyan]0.[/bold cyan] Exit"
    )
    console.print(Panel(menu_text, title="C2C Recruitment & Outreach Automation", expand=False))


def list_and_select_candidate() -> str | None:
    if not client_config.CLIENTS:
        console.print("[red]No candidates configured in client_config.py.[/red]\n")
        return None

    table = Table(title="Configured Client Candidates")
    table.add_column("#", style="cyan")
    table.add_column("Key", style="bold")
    table.add_column("Name")
    table.add_column("Primary Role")
    table.add_column("Resume Status")

    keys = list(client_config.CLIENTS.keys())
    for idx, key in enumerate(keys, start=1):
        profile = client_config.CLIENTS[key]
        role_cfg = client_config.CANDIDATE_ROLES.get(key, {})
        existing, missing = client_config.validate_client_resumes(key)

        if existing and not missing:
            resume_status = f"[green]OK ({len(existing)} found)[/green]"
        elif existing and missing:
            resume_status = f"[yellow]Partial ({len(missing)} missing)[/yellow]"
        else:
            missing_names = ", ".join(str(p) for p in missing) or "none configured"
            resume_status = f"[red]Missing: {missing_names}[/red]"

        table.add_row(
            str(idx),
            key,
            str(profile.get("name", "")),
            str(role_cfg.get("primary_role", "N/A")),
            resume_status,
        )

    console.print(table)
    selection = console.input("Enter candidate # (or press Enter to cancel): ").strip()
    if not selection:
        return None

    if selection.isdigit() and 1 <= int(selection) <= len(keys):
        chosen = keys[int(selection) - 1]
        existing, missing = client_config.validate_client_resumes(chosen)
        if missing:
            console.print(f"[yellow]Warning: missing resume file(s): {[str(p) for p in missing]}[/yellow]\n")
        else:
            console.print(f"[green]Selected '{chosen}' with valid resume: {existing[0]}[/green]\n")
        return chosen

    console.print("[red]Invalid selection.[/red]\n")
    return None


def main() -> None:
    db.init_db()
    active_client: str | None = None

    while True:
        show_menu(active_client)
        choice = console.input("\n[bold yellow]Select an option:[/bold yellow] ").strip()

        if choice == "0":
            console.print("Exiting.")
            break
        elif choice == "1":
            selected = list_and_select_candidate()
            if selected:
                active_client = selected
        else:
            console.print(f"[dim]Option '{choice}' is not implemented yet.[/dim]\n")


if __name__ == "__main__":
    main()
