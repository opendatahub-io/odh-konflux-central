"""Exercise the final task boundary, including lost publication responses."""
import copy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error

from test_version_tests import images, manifest, m, http_response


class Finalization(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.args = SimpleNamespace(data=root / 'data', reports=root / 'reports', artifacts=root / 'artifacts')
        self.args.data.mkdir()
        (self.args.reports / 'smoke').mkdir(parents=True)
        m.write(self.args.data / 'manifest.json', dict(manifest(), images=images()))
        m.write(self.args.reports / 'agent-sandbox-installation.json', dict(m.AGENT_SANDBOX, ready=True))
        (self.args.reports / 'smoke/e2e-odh-smoke-xunit.xml').write_text('<testsuite><testcase/></testsuite>')
        (self.args.reports / 'smoke.exit').write_text('0')
        self.env = {'PIPELINE_UID': 'our-run', 'PIPELINE_STATUS': 'Succeeded',
                    'ARTIFACT_EXIT_CODE_FILE': str(root / 'upload.exit'),
                    'ARTIFACT_STAGING_EXIT_CODE_FILE': str(root / 'stage.exit'),
                    'ARTIFACT_PREPARATION_EXIT_CODE_FILE': str(root / 'credentials.exit'),
                    'ARTIFACT_READY_RESULT': str(root / 'ready'),
                    'ARTIFACT_UPLOAD_READY_RESULT': str(root / 'credentials-ready'),
                    'REGISTRY_CONFIG_FILE': str(root / 'registry.json'),
                    'REGISTRY_UPLOAD_CONFIG_FILE': str(root / 'upload-config.json'),
                    'UPLOAD_SCRIPT_FILE': str(root / 'secure-push-oci.sh'),
                    'ARTIFACT_REFERENCE': 'quay.io/opendatahub/odh-ci-artifacts:openshell-version-1',
                    'TEST_OUTPUT_RESULT': str(root / 'TEST_OUTPUT')}
        (root / 'upload.exit').write_text('0')
        (root / 'stage.exit').write_text('0')
        (root / 'credentials.exit').write_text('0')
        self.receipt = {'immutable': True, 'data': {'receipt.json': json.dumps({'owner_uid': 'our-run', 'requested': True})}}

    def finalize(self):
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'cluster_request', return_value=self.receipt):
            return m.finalize(self.args)

    def test_restart_reuses_the_first_frozen_record_and_successful_output(self):
        first = self.finalize()
        self.assertEqual(first['status'], 'passed')
        with patch.dict(m.os.environ, self.env, clear=True):
            sealed = m.seal(self.args)
            self.assertEqual(json.loads(Path(self.env['TEST_OUTPUT_RESULT']).read_text())['result'], 'SUCCESS')
            Path(self.env['ARTIFACT_EXIT_CODE_FILE']).write_text('1')
            self.assertEqual(m.seal(self.args), sealed)
        with patch.object(m, 'now', return_value='a later timestamp'), patch.object(m, 'cluster_request') as api:
            self.assertEqual(m.finalize(self.args), first)
            api.assert_not_called()

    def test_persistent_package_index_outage_still_publishes_an_infrastructure_error(self):
        import yaml
        from test_coordinator import c, group, REV
        from test_publishing import Git, record

        source = Path(__file__).parents[1]
        pipeline = yaml.safe_load((source / 'version-tests.yaml').read_text())['spec']
        bootstrap = pipeline['tasks'][0]['taskSpec']['steps'][0]['script']
        report = next(task for task in pipeline['finally'] if task['name'] == 'report')
        reporting_code = self.args.data.parent / 'independent-report-code'
        reporting_code.mkdir()
        report_bootstrap = report['taskSpec']['steps'][0]['script'].replace("'/report-code'", repr(str(reporting_code)))
        payloads = {name: (source / name).read_bytes() for name in ('version_tests.py', 'requirements.txt')}
        def download(url, **kwargs):
            return io.BytesIO(payloads[url.rsplit('/', 1)[-1]])
        def install(command, **kwargs):
            if '--no-index' not in command:
                raise m.subprocess.CalledProcessError(1, ['pip', 'package-index-unavailable'])
            self.assertIn('--no-deps', command)
            wheel = command[-1]
            self.assertTrue(wheel.startswith('https://files.pythonhosted.org/'))
            self.assertIn('pyyaml-6.0.3-cp311-cp311-manylinux', wheel)
            self.assertRegex(wheel, r'#sha256=[0-9a-f]{64}$')
        (self.args.data / 'manifest.json').unlink()
        for path in self.args.reports.rglob('*'):
            if path.is_file():
                path.unlink()
        value = group()
        worker = c.worker(value, REV, 2)
        worker['metadata'].update(uid='our-run', creationTimestamp='2026-11-20T12:00:00Z')
        self.env.update(CONFIG_REVISION=REV, DATA_DIR=str(self.args.data), GROUP_ID=value['group_id'],
                        RUN_ID=worker['metadata']['name'], PIPELINE_STATUS='Failed')
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m.urllib.request, 'urlopen', side_effect=download), \
                patch.object(m.subprocess, 'run', side_effect=install):
            with self.assertRaises(m.subprocess.CalledProcessError):
                exec(compile(bootstrap, '<prepare-bootstrap>', 'exec'), {})
        self.assertFalse((self.args.data / 'manifest.json').exists())
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m.urllib.request, 'urlopen', side_effect=download), \
                patch.object(m.subprocess, 'run', side_effect=install) as pip:
            exec(compile(report_bootstrap, '<report-bootstrap>', 'exec'), {})
            command = pip.call_args.args[0]
            self.assertEqual(command[command.index('--target') + 1], str(reporting_code / 'vendor'))
        self.assertEqual((reporting_code / 'version_tests.py').read_bytes(), payloads['version_tests.py'])
        canonical = c.configmap('canonical', 'group', value)
        def api(path):
            if 'openshell-cleanup-' in path:
                return self.receipt
            return worker if '/pipelineruns/' in path else canonical
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'cluster_request', side_effect=api):
            result = m.finalize(self.args)
            self.assertEqual(result['group_id'], value['group_id'])
            self.assertFalse(result['preparation_complete'])
            self.assertEqual(result['status'], 'error')
            self.assertEqual(result['environment'], m.ENVIRONMENT)
            self.assertEqual(result['counts']['total'], 0)
            m.stage_artifacts(self.args)
            m.seal(self.args)
        self.assertEqual(json.loads(Path(self.env['TEST_OUTPUT_RESULT']).read_text())['result'], 'ERROR')
        git = Git(m.public_summary(record()))
        publish = m.publish_record
        with patch.object(m, 'publish_record', side_effect=lambda result, token: publish(result, token, api=git.api)):
            m.publish_frozen(self.args, token='unused')
        self.assertEqual(git.current['status'], 'error')
        self.assertFalse(git.current['preparation_complete'])
        self.assertEqual(git.current['environment'], m.ENVIRONMENT)
        self.assertEqual(git.current['correlation_id'], worker['metadata']['name'])

    def test_failed_missing_and_foreign_cleanup_receipts_never_pass(self):
        self.receipt['data']['receipt.json'] = json.dumps({'owner_uid': 'our-run', 'requested': False})
        self.assertEqual(self.finalize()['status'], 'error')
        (self.args.data / 'test-result.json').unlink()
        self.env['CLEANUP_WAIT_SECONDS'] = '0'
        self.assertEqual(self.finalize()['status'], 'error')
        (self.args.data / 'test-result.json').unlink()
        self.env.pop('CLEANUP_WAIT_SECONDS')
        self.receipt['data']['receipt.json'] = json.dumps({'owner_uid': 'another-run', 'requested': True})
        with self.assertLogs(level='WARNING'):
            result = self.finalize()
        self.assertEqual(result['status'], 'error')
        self.assertFalse(result['cluster_cleanup_requested'])
        self.assertEqual(result['cluster_cleanup_error'], 'invalid_receipt')

    def test_shared_workspace_initialization_and_empty_workspace_reporting(self):
        import yaml
        from test_coordinator import c, group, REV

        source = Path(__file__).parents[1]
        pipeline = yaml.safe_load((source / 'version-tests.yaml').read_text())['spec']
        prepared = self.args.data.parent / 'prepared-pvc/config'
        prepare_bootstrap = pipeline['tasks'][0]['taskSpec']['steps'][0]['script']
        def download(url, **kwargs):
            return io.BytesIO((source / url.rsplit('/', 1)[-1]).read_bytes())
        with patch.dict(m.os.environ, {'CONFIG_REVISION': REV, 'DATA_DIR': str(prepared)}, clear=True), \
                patch.object(m.urllib.request, 'urlopen', side_effect=download), patch.object(m.subprocess, 'run'):
            exec(compile(prepare_bootstrap, '<prepare-bootstrap>', 'exec'), {})
        self.assertTrue((prepared / 'version_tests.py').is_file())
        self.assertTrue((prepared.parent / 'reports').is_dir())
        report = next(task for task in pipeline['finally'] if task['name'] == 'report')
        code = self.args.data.parent / 'report-code'
        code.mkdir()
        bootstrap = report['taskSpec']['steps'][0]['script'].replace("'/report-code'", repr(str(code)))
        self.args.data = self.args.data.parent / 'empty-pvc/config'
        self.args.reports = self.args.data.parent / 'reports'
        value = group()
        worker = c.worker(value, REV, 1)
        worker['metadata'].update(uid='our-run', creationTimestamp='2026-11-20T12:00:00Z')
        self.env.update(CONFIG_REVISION=REV, DATA_DIR=str(self.args.data), GROUP_ID=value['group_id'],
                        RUN_ID=worker['metadata']['name'], PIPELINE_STATUS='Failed')
        with patch.dict(m.os.environ, self.env, clear=True), \
                patch.object(m.urllib.request, 'urlopen', return_value=io.BytesIO((source / 'version_tests.py').read_bytes())), \
                patch.object(m.subprocess, 'run'):
            exec(compile(bootstrap, '<report-bootstrap>', 'exec'), {})
        self.assertEqual((self.args.data / 'config-revision').read_text(), REV)
        canonical = c.configmap('canonical', 'group', value)
        def api(path):
            if 'openshell-cleanup-' in path:
                return self.receipt
            return worker if '/pipelineruns/' in path else canonical
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'cluster_request', side_effect=api):
            result = m.finalize(self.args)
        self.assertEqual(result['status'], 'error')
        self.assertFalse(result['preparation_complete'])
        self.assertEqual(result['counts']['total'], 0)

    def test_missing_receipt_is_polled_before_freezing(self):
        missing = urllib.error.HTTPError('cm', 404, 'missing', {}, None)
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'cluster_request', side_effect=[missing, self.receipt]), patch.object(m.time, 'sleep'):
            self.assertEqual(m.finalize(self.args)['status'], 'passed')

    def test_invalid_cleanup_wait_uses_bounded_default_and_still_publishes(self):
        from test_publishing import Git
        for value in ('invalid', '', '-1', '301'):
            with self.subTest(value=value), patch.dict(m.os.environ, dict(self.env, CLEANUP_WAIT_SECONDS=value), clear=True), \
                    patch.object(m, 'cluster_request', return_value=self.receipt), self.assertLogs(level='WARNING') as logs:
                result = m.finalize(self.args)
                self.assertEqual(result['status'], 'passed')
                m.seal(self.args)
                self.assertIn('300-second default', logs.output[0])
            git = Git()
            publish = m.publish_record
            with patch.object(m, 'publish_record', side_effect=lambda record, token: publish(record, token, api=git.api)):
                m.publish_frozen(self.args, token='unused')
            self.assertEqual(git.current['status'], 'passed')
            (self.args.data / 'test-result.json').unlink()
            (self.args.data / 'summary.json').unlink()

    def test_transient_cleanup_reads_retry(self):
        errors = [urllib.error.HTTPError('cm', code, 'unavailable', {}, None) for code in (408, 429, 500, 503)]
        errors.extend([urllib.error.URLError('connection reset'), TimeoutError('read timed out')])
        for error in errors:
            with self.subTest(error=error), patch.dict(m.os.environ, self.env, clear=True), \
                    patch.object(m, 'cluster_request', side_effect=[error, self.receipt]) as api, patch.object(m.time, 'sleep'):
                result = m.finalize(self.args)
                self.assertEqual(result['status'], 'passed')
                self.assertEqual(api.call_count, 2)
            (self.args.data / 'test-result.json').unlink()

    def test_truncated_cleanup_receipt_is_retried(self):
        with patch.dict(m.os.environ, self.env, clear=True), \
                patch.object(m, 'cluster_request', side_effect=lambda path: m.request('https://example.invalid/receipt')), \
                patch.object(m.urllib.request, 'urlopen', side_effect=[http_response(self.receipt, truncated=True), http_response(self.receipt)]) as api, \
                patch.object(m.time, 'sleep'):
            self.assertEqual(m.finalize(self.args)['status'], 'passed')
        self.assertEqual(api.call_count, 2)

    def test_permanent_cleanup_rejection_publishes_error_without_retry(self):
        from test_publishing import Git, record
        forbidden = urllib.error.HTTPError('cm', 403, 'forbidden', {}, None)
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'cluster_request', side_effect=forbidden) as api, \
                patch.object(m.time, 'sleep') as sleep, self.assertLogs(level='WARNING') as logs:
            result = m.finalize(self.args)
            self.assertEqual(result['status'], 'error')
            self.assertFalse(result['cluster_cleanup_requested'])
            self.assertEqual(result['cluster_cleanup_error'], 'HTTP_403')
            m.seal(self.args)
        api.assert_called_once()
        sleep.assert_not_called()
        self.assertIn('HTTP_403', logs.output[0])
        previous = record()
        previous.update(run_id='previous-1', run_created_at='2026-11-18T12:00:00Z')
        git = Git(m.public_summary(previous))
        publish = m.publish_record
        with patch.object(m, 'publish_record', side_effect=lambda result, token: publish(result, token, api=git.api)):
            m.publish_frozen(self.args, token='unused')
        self.assertEqual(git.current['status'], 'error')
        self.assertEqual(git.current['cluster_cleanup_error'], 'HTTP_403')

    def test_cleanup_read_outage_freezes_error_at_the_existing_deadline(self):
        unavailable = urllib.error.HTTPError('cm', 503, 'unavailable', {}, None)
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m.time, 'monotonic', side_effect=[0, 1, 301]), \
                patch.object(m, 'cluster_request', side_effect=unavailable), patch.object(m.time, 'sleep'):
            result = m.finalize(self.args)
        self.assertEqual(result['status'], 'error')
        self.assertFalse(result['cluster_cleanup_requested'])
        self.assertEqual(json.loads((self.args.data / 'test-result.json').read_text()), result)

    def test_oci_failure_changes_result_to_error_and_standard_error_output(self):
        self.finalize()
        Path(self.env['ARTIFACT_EXIT_CODE_FILE']).write_text('1')
        with patch.dict(m.os.environ, self.env, clear=True):
            sealed = m.seal(self.args)
        self.assertEqual(sealed['status'], 'error')
        self.assertEqual(sealed['artifacts']['status'], 'error')
        self.assertEqual(json.loads(Path(self.env['TEST_OUTPUT_RESULT']).read_text())['result'], 'ERROR')

    def test_upload_preparation_failures_skip_upload_and_publish_error(self):
        import yaml
        from test_publishing import Git, record
        pipeline = yaml.safe_load((Path(__file__).parents[1] / 'version-tests.yaml').read_text())['spec']
        report = next(task for task in pipeline['finally'] if task['name'] == 'report')['taskSpec']
        registry = next(volume for volume in report['volumes'] if volume['name'] == 'registry')
        self.assertEqual(registry['emptyDir'], {})
        source = next(volume for volume in report['volumes'] if volume['name'] == 'registry-source')
        self.assertTrue(source['secret']['optional'])
        steps = {step['name']: step for step in report['steps']}
        self.assertEqual(steps['prepare-upload']['onError'], 'continue')
        self.assertFalse(any('subPath' in mount for step in report['steps'] for mount in step.get('volumeMounts', [])))
        self.assertIn({'name': 'registry', 'mountPath': '/home/tool-box/.docker', 'readOnly': True},
                      steps['upload']['volumeMounts'])
        condition = {'input': '$(steps.prepare-upload.results.ready)', 'operator': 'in', 'values': ['true']}
        self.assertIn(condition, steps['upload']['when'])
        self.finalize()
        valid = '{"auths":{"quay.io":{"auth":"test-fixture"}}}'
        unavailable = urllib.error.HTTPError('exporter', 503, 'unavailable', {}, None)
        self.addCleanup(unavailable.close)
        for content in (None, 'invalid-json', '{}', '{"auths":{"quay.io":{}}}', valid):
            with self.subTest(content=content), patch.dict(m.os.environ, self.env, clear=True):
                if content is not None:
                    Path(self.env['REGISTRY_CONFIG_FILE']).write_text(content)
                with patch.object(m.urllib.request, 'urlopen', side_effect=unavailable), self.assertRaises((ValueError, urllib.error.HTTPError)):
                    m.prepare_upload()
                self.assertEqual(Path(self.env['ARTIFACT_UPLOAD_READY_RESULT']).read_text(), 'false')
                Path(self.env['ARTIFACT_PREPARATION_EXIT_CODE_FILE']).write_text('1')
                result = m.seal(self.args)
                self.assertEqual(result['status'], 'error')
                self.assertEqual(result['artifacts']['reason'], 'upload_preparation_failed')
                previous = record()
                previous.update(run_id='previous-1', run_created_at='2026-11-18T12:00:00Z')
                git = Git(m.public_summary(previous))
                publish = m.publish_record
                with patch.object(m, 'publish_record', side_effect=lambda result, token: publish(result, token, api=git.api)):
                    m.publish_frozen(self.args, token='unused')
                self.assertEqual(git.current['status'], 'error')
                (self.args.data / 'summary.json').unlink()

    def test_upload_preparation_stages_the_pinned_shared_script_and_credentials(self):
        script = '#!/bin/bash\nexit 0\n'
        definition = ('spec:\n  script: |\n    #!/bin/bash\n    exit 0\n').encode()
        credentials = {'auths': {'quay.io': {'auth': 'test-fixture'}}}
        with patch.dict(m.os.environ, self.env, clear=True), \
                patch.object(m.urllib.request, 'urlopen', return_value=io.BytesIO(definition)) as download:
            Path(self.env['REGISTRY_CONFIG_FILE']).write_text(json.dumps(credentials))
            m.prepare_upload()
            self.assertEqual(Path(self.env['ARTIFACT_UPLOAD_READY_RESULT']).read_text(), 'true')
        download.assert_called_once_with(m.OCI_EXPORTER, timeout=30)
        self.assertRegex(m.OCI_EXPORTER, r'/[0-9a-f]{40}/stepactions/')
        self.assertEqual(Path(self.env['UPLOAD_SCRIPT_FILE']).read_text(), script)
        self.assertEqual(json.loads(Path(self.env['REGISTRY_UPLOAD_CONFIG_FILE']).read_text()), credentials)

    def test_publisher_retry_after_lost_success_response_uses_identical_record(self):
        self.finalize()
        with patch.dict(m.os.environ, self.env, clear=True):
            sealed = m.seal(self.args)
        committed = []
        def publish(record, token):
            committed.append(copy.deepcopy(record))
            if len(committed) == 1:
                raise TimeoutError('Git commit succeeded but response was lost')
        with patch.object(m, 'publish_record', side_effect=publish), patch.object(m.time, 'sleep'):
            m.publish_frozen(self.args, token='test-placeholder')
            m.publish_frozen(self.args, token='test-placeholder')
        self.assertEqual(committed, [sealed, sealed, sealed])

    def test_truncated_successful_git_update_is_verified_without_a_second_write(self):
        from test_publishing import Git
        self.finalize()
        with patch.dict(m.os.environ, self.env, clear=True):
            m.seal(self.args)
        git = Git()
        def network(request, **kwargs):
            values = {'method': request.get_method()}
            if request.data:
                values['data'] = json.loads(request.data)
            result = git.api(request.full_url, **values)
            return http_response(result, truncated=request.get_method() == 'PATCH')
        publish = m.publish_record
        with patch.object(m.urllib.request, 'urlopen', side_effect=network), patch.object(m.time, 'sleep'), \
                patch.object(m, 'publish_record', side_effect=lambda result, token: publish(result, token, api=m.request)):
            m.publish_frozen(self.args, token='unused')
        self.assertEqual(git.writes, 1)
        self.assertEqual(git.current['status'], 'passed')

    def test_artifacts_exclude_raw_output_and_preserve_only_anonymous_outcomes(self):
        marker = 'sensitive-value-do-not-export'
        (self.args.reports / 'smoke/e2e-odh-smoke-xunit.xml').write_text(
            '<testsuite><properties><property name="secret" value="' + marker + '"/></properties>'
            '<testcase name="' + marker + '" file="' + marker + '"><failure message="' + marker + '">' + marker + '</failure>'
            '<system-out>' + marker + '</system-out></testcase><testcase name="' + marker + '"><skipped>' + marker + '</skipped></testcase>'
            '<testcase name="' + marker + '"><error>' + marker + '</error></testcase><testcase name="' + marker + '"/></testsuite>')
        self.finalize()
        (self.args.reports / 'kubeconfig.json').write_text('private')
        (self.args.reports / 'copy.json').symlink_to(self.args.reports / 'kubeconfig.json')
        (self.args.reports / 'test-result.json').write_text('untrusted diagnostic')
        for name in ('run.log', 'report.html', 'diagnostic.json', 'phase.txt'):
            (self.args.reports / 'smoke' / name).write_text(marker)
        self.args.artifacts.mkdir()
        (self.args.artifacts / 'stale.log').write_text(marker)
        with patch.dict(m.os.environ, self.env, clear=True):
            m.stage_artifacts(self.args)
        self.assertEqual(Path(self.env['ARTIFACT_READY_RESULT']).read_text(), 'true')
        files = sorted(str(path.relative_to(self.args.artifacts)) for path in self.args.artifacts.rglob('*') if path.is_file())
        self.assertEqual(files, ['smoke/e2e-odh-smoke-xunit.xml', 'test-result.json'])
        for name in files:
            self.assertNotIn(marker, (self.args.artifacts / name).read_text())
        cases = list(m.ET.parse(self.args.artifacts / files[0]).getroot().iter('testcase'))
        self.assertEqual([case.attrib for case in cases], [{'name': 'case-' + str(index), 'classname': 'smoke'} for index in range(1, 5)])
        self.assertEqual([[child.tag for child in case] for case in cases], [['failure'], ['skipped'], ['error'], []])
        result = json.loads((self.args.artifacts / 'test-result.json').read_text())
        self.assertEqual(result['test_summary'], {'Failed': 2, 'Passed': 1, 'Skipped': 1, 'Total': 4})
        self.assertNotIn('snapshot_uid', (self.args.artifacts / 'test-result.json').read_text())

    def test_staging_failure_skips_upload_and_publishes_an_error_over_previous_pass(self):
        import yaml
        from test_publishing import Git, record

        pipeline = yaml.safe_load((Path(__file__).parents[1] / 'version-tests.yaml').read_text())['spec']
        report = next(task for task in pipeline['finally'] if task['name'] == 'report')['taskSpec']
        steps = {step['name']: step for step in report['steps']}
        self.assertEqual(steps['stage-artifacts']['onError'], 'continue')
        self.assertEqual(steps['stage-artifacts']['results'], [{'name': 'ready'}])
        self.assertEqual(steps['stage-artifacts']['env'], [{'name': 'ARTIFACT_READY_RESULT', 'value': '$(step.results.ready.path)'}])
        self.assertIn({'input': '$(steps.stage-artifacts.results.ready)', 'operator': 'in', 'values': ['true']}, steps['upload']['when'])
        seal_env = {item['name']: item['value'] for item in steps['seal']['env']}
        self.assertEqual(seal_env['ARTIFACT_EXIT_CODE_FILE'], '$(steps.step-upload.exitCode.path)')
        self.assertEqual(seal_env['ARTIFACT_STAGING_EXIT_CODE_FILE'], '$(steps.step-stage-artifacts.exitCode.path)')

        for failure in ('size', 'expanded', 'write'):
            with self.subTest(failure=failure):
                self.finalize()
                report = self.args.reports / 'smoke/e2e-odh-smoke-xunit.xml'
                # A sparse report exercises the real limit without allocating 101 MiB.
                if failure == 'size':
                    with report.open('wb') as stream:
                        stream.truncate(101 * 1024 * 1024)
                    copy_error = None
                elif failure == 'expanded':
                    report.write_text('<testsuite>' + '<testcase/>' * 100 + '</testsuite>')
                    copy_error = None
                else:
                    copy_error = OSError('diagnostic copy failed')
                limit = report.stat().st_size + (self.args.data / 'test-result.json').stat().st_size if failure == 'expanded' else m.ARTIFACT_LIMIT
                with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'ARTIFACT_LIMIT', limit):
                    write = m.write
                    with patch.object(m, 'write', side_effect=copy_error or write) as copying:
                        with self.assertRaises(OSError if failure == 'write' else ValueError):
                            m.stage_artifacts(self.args)
                        if failure == 'size':
                            copying.assert_not_called()
                    ready = Path(self.env['ARTIFACT_READY_RESULT']).read_text()
                    self.assertNotIn(ready, steps['upload']['when'][0]['values'])
                    Path(self.env['ARTIFACT_STAGING_EXIT_CODE_FILE']).write_text('1')
                    Path(self.env['ARTIFACT_EXIT_CODE_FILE']).unlink(missing_ok=True)
                    result = m.seal(self.args)
                self.assertEqual(result['status'], 'error')
                self.assertEqual(result['artifacts']['reason'], 'staging_failed')
                self.assertEqual(json.loads(Path(self.env['TEST_OUTPUT_RESULT']).read_text())['result'], 'ERROR')
                previous = record()
                previous['run_created_at'] = '2026-11-18T12:00:00Z'
                previous['run_id'] = 'older-1'
                git = Git(m.public_summary(previous))
                publish = m.publish_record
                with patch.object(m, 'publish_record', side_effect=lambda value, token: publish(value, token, api=git.api)):
                    m.publish_frozen(self.args, token='unused')
                self.assertEqual(git.current['status'], 'error')
                (self.args.data / 'summary.json').unlink()
                report.write_text('<testsuite><testcase/></testsuite>')


class IndependentCleanup(unittest.TestCase):
    def test_actual_cleanup_script_deletes_only_owned_claim_with_uid_precondition(self):
        import yaml
        pipeline = yaml.safe_load((Path(__file__).parents[1] / 'version-tests.yaml').read_text())
        script = next(task for task in pipeline['spec']['finally'] if task['name'] == 'cleanup-cluster')['taskSpec']['steps'][0]['script']
        namespace = {}
        # Run the actual body with an injected API, avoiding service-account bootstrap.
        body = script[script.index("uid = os.environ['PIPELINE_UID']"):]
        own = {'metadata': {'name': 'own', 'uid': 'claim-uid', 'ownerReferences': [{'kind': 'PipelineRun', 'uid': 'our-run'}]}}
        other = {'metadata': {'name': 'other', 'uid': 'other-uid', 'ownerReferences': [{'kind': 'PipelineRun', 'uid': 'another-run'}]}}
        calls = []
        def api(path, method='GET', value=None):
            calls.append((path, method, value))
            return {'items': [own, other]} if method == 'GET' else {}
        import datetime
        import os
        import time
        import urllib.parse
        namespace.update(api=api, namespace='tenant', os=os, json=json, datetime=datetime, time=time, urllib=urllib)
        with patch.dict(os.environ, {'PIPELINE_UID': 'our-run'}):
            exec(compile(body, '<cleanup>', 'exec'), namespace)
        deletions = [(path, value) for path, method, value in calls if method == 'DELETE']
        self.assertEqual(len(deletions), 1)
        self.assertTrue(deletions[0][0].endswith('/own'))
        self.assertEqual(deletions[0][1]['preconditions'], {'uid': 'claim-uid'})
        receipt = json.loads(calls[-1][2]['data']['receipt.json'])
        self.assertTrue(receipt['requested'])

    def test_real_cleanup_api_retries_with_uid_preconditions_and_bounds_failures(self):
        import datetime
        import os
        import time
        import yaml
        pipeline = yaml.safe_load((Path(__file__).parents[1] / 'version-tests.yaml').read_text())
        script = next(task for task in pipeline['spec']['finally'] if task['name'] == 'cleanup-cluster')['taskSpec']['steps'][0]['script']
        body = script[script.index('deadline = time.monotonic()'):]
        own = {'metadata': {'name': 'owned', 'uid': 'claim-uid', 'ownerReferences': [{'kind': 'PipelineRun', 'uid': 'our-run'}]}}
        for scenario in ('recover', 'already-deleted', 'persistent', 'forbidden'):
            with self.subTest(scenario=scenario):
                clock = [0]
                deletions = []
                receipts = []
                def network(request, **kwargs):
                    if request.get_method() == 'GET':
                        return http_response({'items': [own]})
                    if request.get_method() == 'POST':
                        receipts.append(json.loads(request.data))
                        return http_response({})
                    deletions.append(json.loads(request.data))
                    if scenario == 'forbidden':
                        raise urllib.error.HTTPError(request.full_url, 403, 'forbidden', {}, None)
                    if scenario == 'persistent' or len(deletions) == 1:
                        raise urllib.error.HTTPError(request.full_url, 503, 'unavailable', {}, None)
                    if scenario == 'already-deleted':
                        raise urllib.error.HTTPError(request.full_url, 404, 'gone', {}, None)
                    return http_response({})
                namespace = dict(base='https://example.invalid', headers={}, context=None, namespace='tenant',
                                 os=os, json=json, datetime=datetime, time=time, urllib=m.urllib, http=m.http)
                with patch.dict(os.environ, {'PIPELINE_UID': 'our-run'}), \
                        patch.object(m.urllib.request, 'urlopen', side_effect=network), \
                        patch.object(time, 'monotonic', side_effect=lambda: clock[0]), \
                        patch.object(time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + 60)):
                    if scenario in ('persistent', 'forbidden'):
                        with self.assertRaises(SystemExit):
                            exec(compile(body, '<real-cleanup-api>', 'exec'), namespace)
                    else:
                        exec(compile(body, '<real-cleanup-api>', 'exec'), namespace)
                self.assertTrue(all(item['preconditions'] == {'uid': 'claim-uid'} for item in deletions))
                self.assertEqual(len(deletions), 1 if scenario == 'forbidden' else 4 if scenario == 'persistent' else 2)
                receipt = json.loads(receipts[-1]['data']['receipt.json'])
                self.assertEqual(receipt['requested'], scenario in ('recover', 'already-deleted'))
