"""Explicit runtime health/recovery probe; never installs dependencies."""

from django.core.management.base import BaseCommand, CommandError
from apps.api_testing.scripting import SCRIPT_LANGUAGES, is_executable_language


class Command(BaseCommand):
    help = 'Check the configured script runtimes and recover orphaned workers'

    def handle(self, *args, **options):
        for language, adapter in SCRIPT_LANGUAGES.items():
            if not is_executable_language(language):
                continue
            try:
                runtime = adapter.create_runtime()
                recovered = runtime.recover()
                version = adapter.probe(runtime)
            except Exception as exc:
                raise CommandError(f'{adapter.label}: {exc}') from exc
            self.stdout.write(self.style.SUCCESS(
                f'{adapter.label} runtime ready; recovered={recovered}; version={version}'))
