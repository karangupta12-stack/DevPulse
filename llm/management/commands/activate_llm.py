from django.core.management.base import BaseCommand, CommandError
from llm import configuration, service


class Command(BaseCommand):
    help = 'Activate the configured LLM provider after active requests drain.'

    def handle(self, *args, **options):
        try:
            generation = configuration.activate()
        except service.Unavailable:
            raise CommandError('Invalid configuration or active requests remain.') from None
        self.stdout.write(f'LLM configuration generation {generation} activated.')
