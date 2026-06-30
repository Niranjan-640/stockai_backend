import csv
import io
from pathlib import Path

import requests
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from stocks.models import Stock


NIFTY_50_CSV_URL = (
    "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv"
)


class Command(BaseCommand):
    help = "Synchronize active stocks with the official NSE Nifty 50 constituent CSV."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            help="Optional local NSE-format CSV path (useful for offline loading/tests).",
        )
        parser.add_argument(
            "--keep-missing",
            action="store_true",
            help="Do not deactivate existing stocks absent from the imported Nifty 50 file.",
        )

    def handle(self, *args, **options):
        content = self._read_content(options.get("source"))
        rows = list(csv.DictReader(io.StringIO(content.lstrip("\ufeff"))))
        required = {"Company Name", "Industry", "Symbol"}
        if not rows or not required.issubset(rows[0]):
            raise CommandError(
                "The constituent CSV is empty or missing Company Name, Industry, or Symbol."
            )

        imported_symbols = set()
        created = updated = 0
        with transaction.atomic():
            for row in rows:
                raw_symbol = row["Symbol"].strip().upper()
                if not raw_symbol:
                    continue
                symbol = raw_symbol if "." in raw_symbol else f"{raw_symbol}.NS"
                imported_symbols.add(symbol)
                _, was_created = Stock.objects.update_or_create(
                    symbol=symbol,
                    defaults={
                        "company_name": row["Company Name"].strip(),
                        "sector": row["Industry"].strip(),
                        "is_active": True,
                    },
                )
                created += int(was_created)
                updated += int(not was_created)

            deactivated = 0
            if not options["keep_missing"]:
                deactivated = Stock.objects.filter(is_active=True).exclude(
                    symbol__in=imported_symbols
                ).update(is_active=False)

        cache.clear()
        self.stdout.write(
            self.style.SUCCESS(
                f"Nifty 50 synchronized: {created} created, {updated} updated, "
                f"{deactivated} deactivated ({len(imported_symbols)} active symbols)."
            )
        )

    def _read_content(self, source):
        if source:
            path = Path(source).expanduser().resolve()
            if not path.is_file():
                raise CommandError(f"CSV file does not exist: {path}")
            return path.read_text(encoding="utf-8-sig")
        try:
            response = requests.get(
                NIFTY_50_CSV_URL,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; StockDashboard/1.0)",
                    "Accept": "text/csv,*/*",
                },
                timeout=30,
            )
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            raise CommandError(f"Could not download the NSE constituent CSV: {exc}") from exc
