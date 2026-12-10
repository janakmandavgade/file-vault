import logging
import time

from django.core.management.base import BaseCommand

from chunkstore import gc
from vault import dlcache, uploads
from vault.models import File

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = ('Expire upload sessions, delete unreferenced chunks, trim the download cache. '
            'With --loop, repeat every --interval seconds (the worker container).')

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true')
        parser.add_argument('--interval', type=int, default=600)
        parser.add_argument('--sweep-every', type=int, default=144,
                            help='Run the orphan-file sweep every N iterations (default: daily at 10 min).')

    def handle(self, *args, **opts):
        iteration = 0
        while True:
            try:
                self.run_once(sweep=(iteration % opts['sweep_every'] == 0))
            except Exception:
                logger.exception('Maintenance run failed')
                if not opts['loop']:
                    raise
            if not opts['loop']:
                break
            iteration += 1
            time.sleep(opts['interval'])

    def run_once(self, sweep=False):
        expired = uploads.expire_sessions()
        collected = gc.collect_garbage()
        known = set(File.objects.values_list('content_hash', flat=True).distinct())
        dropped = dlcache.drop_unreferenced(known)
        evicted = dlcache.evict()
        swept = gc.sweep_orphan_files() if sweep else 0
        self.stdout.write(f'maintenance: expired_sessions={expired} chunks_gc={collected} '
                          f'cache_dropped={dropped} cache_evicted={evicted} orphans_swept={swept}')
