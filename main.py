from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel

load_dotenv()
console = Console()


def show_menu() -> None:
    menu_text = (
        "[bold cyan]1.[/bold cyan] Select Client Candidate\n"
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


def main() -> None:
    while True:
        show_menu()
        choice = console.input("\n[bold yellow]Select an option:[/bold yellow] ").strip()
        if choice == "0":
            console.print("Exiting.")
            break
        console.print(f"[dim]Option '{choice}' is not implemented yet.[/dim]\n")


if __name__ == "__main__":
    main()