"""Measure the worker's matching path against disposable synthetic data."""
import resource
from pathlib import Path
from statistics import median
from time import perf_counter
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model

from alerts.models import Alert
from monitoring.collection import prepare_page

db_path = Path(settings.DATABASES["default"]["NAME"])
if db_path.parent.name != "functional-benchmark" or settings.TELEGRAM_BOT_USERNAME != "-":
    raise SystemExit("Use a disposable functional-benchmark database with Telegram disabled.")
if get_user_model().objects.exists():
    raise SystemExit("Use an empty benchmark database.")

owner = get_user_model().objects.create_user("synthetic-benchmark")
exact = "Ecomaster ar-condicionado com Wi-Fi, 220V, 12000 BTUs e SSD 1TB por R$ 999."
variant = "Eco Master ar condicionado com WiFi, 220 V, 12 mil BTU e SSD 1 TB por R$ 999."
print("alerts,mode,scenario,characters_per_message,page_ms,matched_alerts")
for count in (20, 100, 500):
    for mode in ("precise", "flexible"):
        Alert.objects.filter(owner=owner).delete()
        Alert.objects.bulk_create([
            Alert(
                name=f"Benchmark {i}", owner=owner, match_mode=mode,
                required_terms="Ecomaster|12000 BTUs|220V" if i % 5 else "RTX 4060",
                alternative_terms="Wi-Fi|SSD 1TB", excluded_terms="usado|recondicionado", max_price_cents=100000,
            )
            for i in range(count)
        ])
        for scenario, padding, suffix in (
            ("short", "", ""),
            ("long", " Condição informada pela fonte." * 122, ""),
            ("multi", "", " no Pix ou 10x de R$ 110 sem juros\n"
             "Celular OLED por R$ 599 no cartão com R$ 40 de cashback"),
        ):
            messages = [
                SimpleNamespace(message=((exact if index % 2 else variant).rstrip(".") + suffix + padding))
                for index in range(100)
            ]
            elapsed = []
            for _ in range(3):
                start = perf_counter()
                page = prepare_page(messages)
                elapsed.append((perf_counter() - start) * 1000)
            matched = sum(len(items) for _, _, matches in page for items in matches.values())
            print(f"{count},{mode},{scenario},{len(messages[0].message)},{median(elapsed):.1f},{matched}", flush=True)
print(f"Peak process RSS: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f} MiB")
