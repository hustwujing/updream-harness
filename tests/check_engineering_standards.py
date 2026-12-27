"""Offline engineering checks. Never use a configured deployment database."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def disposable_postgres():
    binaries = Path(subprocess.check_output(['pg_config', '--bindir'], text=True).strip())
    run = ['runuser', '-u', 'postgres', '--'] if os.geteuid() == 0 else []
    with tempfile.TemporaryDirectory(dir=ROOT/'.data', prefix='pg-') as directory:
        if run:
            shutil.chown(directory, user='postgres')
        def pg(binary, *args):
            subprocess.run([*run, binaries/binary, *args], cwd=directory, check=True,
                           stdout=subprocess.DEVNULL)
        pg('initdb', '-D', 'cluster', '-U', 'postgres', '--auth-local=trust',
           '--auth-host=reject', '--no-sync', '--encoding=UTF8', '--locale=C')
        pg('pg_ctl', '-D', 'cluster', '-l', 'server.log', '-o',
           "-c listen_addresses='' -k .", '-w', 'start')
        try:
            yield str(Path(directory)/'cluster')
        finally:
            pg('pg_ctl', '-D', 'cluster', '-m', 'fast', '-w', 'stop')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres', action='store_true', help='start an isolated Unix-socket cluster')
    parser.add_argument('--capacity', type=Path, help='JSON pool inventory for one cluster resource')
    args = parser.parse_args()
    data = ROOT/'.data'
    data.mkdir(exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(ROOT/'src'), TMPDIR=str(data))
    for key in ('ENGINEERING_PG_SOCKET', 'PARALLEL_TEST_POSTGRES_URL', 'SANDBOX_RUNTIME_BUNDLE_ROOT',
                'HARNESS_TASK_MODE'):
        env.pop(key, None)
    def check(*tests):
        # The repository default basetemp is shared and pytest deletes it on startup.
        with tempfile.TemporaryDirectory(dir=data, prefix='eng-') as temp:
            subprocess.run([sys.executable, '-m', 'pytest', '-q', '-s',
                            '--basetemp', str(Path(temp)/'cases'), '-o', 'cache_dir=' + str(Path(temp)/'cache'), *tests],
                           env=env, cwd=ROOT, check=True)

    check('tests/test_engineering_standards.py', 'tests/test_sql_scan_budget.py::test_scan_guard_rejects_hidden_work',
          'tests/test_model_usage_report.py', 'tests/test_object_gc.py', 'tests/test_checkpoint_versions.py',
          'tests/test_domain_handoff.py', 'tests/test_projection_faults.py',
          'tests/test_thread_navigation.py::test_transcript_delta_covers_mutation_removal_and_bounded_replay',
          'tests/test_thread_navigation.py::test_http_delta_payload_budget_and_owner_check',
          'tests/test_gateway_security.py', 'tests/test_gateway_input_estimate.py',
          'tests/test_gateway.py', 'tests/test_allocation_dispatch.py', 'tests/test_media_service.py',
          'tests/test_job_coordinator.py', 'tests/test_media_catalog.py', 'tests/test_thread_read.py',
          'tests/test_job_catalog.py', 'tests/test_runtime_bundle.py', 'tests/test_model_activity.py',
          'tests/test_runtime_configuration.py', 'tests/test_deepseek_runner.py',
          'tests/test_runtime_client.py', 'tests/test_media_job_adapter.py',
          'tests/test_adapters.py', 'tests/test_module_boundaries.py', 'tests/test_configuration_reference.py',
          'tests/test_broker.py::test_local_model_ingress_error_uses_durable_evidence',
          'tests/test_public_error_projection.py', 'tests/test_error_envelope.py')
    if args.capacity:
        subprocess.run([sys.executable, ROOT/'tests/capacity_budget.py', args.capacity.resolve()],
                       env=env, cwd=ROOT, check=True)
    else:
        print('Deployment capacity NOT RUN (use --capacity FILE)', flush=True)
    if args.postgres:
        with disposable_postgres() as socket:
            env['ENGINEERING_PG_SOCKET'] = socket
            env['PARALLEL_TEST_POSTGRES_URL'] = (
                'postgresql+asyncpg://postgres@/postgres?' + urlencode({'host':socket}))
            check('tests/test_database_capacity.py', 'tests/test_thread_navigation.py::test_latest_transcript_pages_and_deferred_tools',
                  'tests/test_sql_scan_budget.py::test_event_replay_scan_budget',
                  'tests/test_sql_scan_budget.py::test_thread_summary_history_budget',
                  'tests/test_task_projection_postgres.py', 'tests/test_budget_postgres_concurrency.py')
    else:
        print('PostgreSQL scan budget NOT RUN (use --postgres)')


if __name__ == '__main__':
    main()
