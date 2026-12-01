from __future__ import annotations

import typer
from rich.console import Console

from app.importers.import_sp_tools import run_import
from app.shopify.export_csv import export_shopify_csv
from app.importers.president_safety_catalog import import_catalog as import_ps_catalog, verify as verify_ps_catalog
from app.core.database import DATABASE_PATH
from pathlib import Path

app = typer.Typer()
console = Console()


@app.command()
def import_sp_tools():
    """Importeer SP Tools Excel + productdetails.csv naar SQLite."""
    run_import()


@app.command()
def export_shopify(limit: int = 100, output: str = "shopify_batch_001.csv"):
    """Exporteer Shopify CSV vanuit de database."""
    path = export_shopify_csv(limit=limit, output_name=output)
    console.print(f"[green]Shopify CSV gemaakt:[/green] {path}")


@app.command()
def run_all(limit: int = 100):
    """Importeer data en maak direct een eerste Shopify CSV."""
    run_import()
    path = export_shopify_csv(limit=limit)
    console.print(f"[green]Klaar:[/green] {path}")


@app.command()
def import_president_safety_catalog(source: Path, missing: Path, partial: Path, conflicts: Path):
    """Importeer de volledige PS Elastic-catalogus en duurzame coveragequeues in PIM."""
    result=import_ps_catalog(DATABASE_PATH,source,missing,partial,conflicts)
    console.print_json(data=result)

@app.command()
def verify_president_safety_catalog():
    """Controleer de laatste volledige PS-catalogusimport read-only."""
    console.print_json(data=verify_ps_catalog(DATABASE_PATH))


if __name__ == "__main__":
    app()
