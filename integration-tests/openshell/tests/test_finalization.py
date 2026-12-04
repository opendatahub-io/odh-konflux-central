"""Exercise the final task boundary, including lost publication responses."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error

from test_version_tests import images, manifest, m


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
                    'ARTIFACT_READY_RESULT': str(root / 'ready'),
                    'ARTIFACT_REFERENCE': 'quay.io/opendatahub/odh-ci-artifacts:openshell-version-1',
                    'TEST_OUTPUT_RESULT': str(root / 'TEST_OUTPUT')}
        (root / 'upload.exit').write_text('0')
        (root / 'stage.exit').write_text('0')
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

    def test_failed_missing_and_foreign_cleanup_receipts_never_pass(self):
        self.receipt['data']['receipt.json'] = json.dumps({'owner_uid': 'our-run', 'requested': False})
        self.assertEqual(self.finalize()['status'], 'error')
        (self.args.data / 'test-result.json').unlink()
        self.env['CLEANUP_WAIT_SECONDS'] = '0'
        self.assertEqual(self.finalize()['status'], 'error')
        (self.args.data / 'test-result.json').unlink()
        self.env.pop('CLEANUP_WAIT_SECONDS')
        self.receipt['data']['receipt.json'] = json.dumps({'owner_uid': 'another-run', 'requested': True})
        with self.assertRaisesRegex(ValueError, 'another run'):
            self.finalize()

    def test_missing_receipt_is_polled_before_freezing(self):
        missing = urllib.error.HTTPError('cm', 404, 'missing', {}, None)
        with patch.dict(m.os.environ, self.env, clear=True), patch.object(m, 'cluster_request', side_effect=[missing, self.receipt]), patch.object(m.time, 'sleep'):
            self.assertEqual(m.finalize(self.args)['status'], 'passed')

    def test_transient_cleanup_reads_retry_and_permanent_errors_remain_visible(self):
        errors = [urllib.error.HTTPError('cm', code, 'unavailable', {}, None) for code in (408, 429, 500, 503)]
        errors.extend([urllib.error.URLError('connection reset'), TimeoutError('read timed out')])
        for error in errors:
            with self.subTest(error=error), patch.dict(m.os.environ, self.env, clear=True), \
                    patch.object(m, 'cluster_request', side_effect=[error, self.receipt]) as api, patch.object(m.time, 'sleep'):
                result = m.finalize(self.args)
                self.assertEqual(result['status'], 'passed')
                self.assertEqual(api.call_count, 2)
            (self.args.data / 'test-result.json').unlink()
        forbidden = urllib.error.HTTPError('cm', 403, 'forbidden', {}, None)
        with patch.dict(m.os.environ, self.env, clear=True), \
                patch.object(m, 'cluster_request', side_effect=forbidden), self.assertRaises(urllib.error.HTTPError):
            m.finalize(self.args)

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

    def test_artifact_staging_excludes_credentials_and_symlinks(self):
        self.finalize()
        (self.args.reports / 'kubeconfig.json').write_text('private')
        (self.args.reports / 'copy.json').symlink_to(self.args.reports / 'kubeconfig.json')
        (self.args.reports / 'test-result.json').write_text('untrusted diagnostic')
        with patch.dict(m.os.environ, self.env, clear=True):
            m.stage_artifacts(self.args)
        self.assertEqual(Path(self.env['ARTIFACT_READY_RESULT']).read_text(), 'true')
        self.assertTrue((self.args.artifacts / 'smoke/e2e-odh-smoke-xunit.xml').is_file())
        self.assertTrue((self.args.artifacts / 'test-result.json').is_file())
        self.assertEqual((self.args.artifacts / 'test-result.json').read_text(), (self.args.data / 'test-result.json').read_text())
        self.assertFalse((self.args.artifacts / 'kubeconfig.json').exists())
        self.assertFalse((self.args.artifacts / 'copy.json').exists())

    def test_staging_failure_skips_upload_and_publishes_an_error_over_previous_pass(self):
        import yaml
        from test_publishing import Git, record

        pipeline = yaml.safe_load((Path(__file__).parents[1] / 'version-tests.yaml').read_text())['spec']
        report = next(task for task in pipeline['finally'] if task['name'] == 'report')['taskSpec']
        steps = {step['name']: step for step in report['steps']}
        self.assertEqual(steps['stage-artifacts']['onError'], 'continue')
        self.assertEqual(steps['stage-artifacts']['results'], [{'name': 'ready'}])
        self.assertEqual(steps['stage-artifacts']['env'], [{'name': 'ARTIFACT_READY_RESULT', 'value': '$(step.results.ready.path)'}])
        self.assertEqual(steps['upload']['when'], [{'input': '$(steps.stage-artifacts.results.ready)', 'operator': 'in', 'values': ['true']}])
        seal_env = {item['name']: item['value'] for item in steps['seal']['env']}
        self.assertEqual(seal_env['ARTIFACT_EXIT_CODE_FILE'], '$(steps.step-upload.exitCode.path)')
        self.assertEqual(seal_env['ARTIFACT_STAGING_EXIT_CODE_FILE'], '$(steps.step-stage-artifacts.exitCode.path)')

        for failure in ('size', 'copy'):
            with self.subTest(failure=failure):
                self.finalize()
                # A sparse file exercises the real limit without allocating 101 MiB.
                if failure == 'size':
                    with (self.args.reports / 'large.log').open('wb') as stream:
                        stream.truncate(101 * 1024 * 1024)
                    copy_error = None
                else:
                    copy_error = OSError('diagnostic copy failed')
                with patch.dict(m.os.environ, self.env, clear=True), \
                        patch.object(m.shutil, 'copyfile', side_effect=copy_error) as copying:
                    with self.assertRaises(ValueError if failure == 'size' else OSError):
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
                (self.args.reports / 'large.log').unlink(missing_ok=True)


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
        import urllib.parse
        namespace.update(api=api, namespace='tenant', os=os, json=json, datetime=datetime, urllib=urllib)
        with patch.dict(os.environ, {'PIPELINE_UID': 'our-run'}):
            exec(compile(body, '<cleanup>', 'exec'), namespace)
        deletions = [(path, value) for path, method, value in calls if method == 'DELETE']
        self.assertEqual(len(deletions), 1)
        self.assertTrue(deletions[0][0].endswith('/own'))
        self.assertEqual(deletions[0][1]['preconditions'], {'uid': 'claim-uid'})
        receipt = json.loads(calls[-1][2]['data']['receipt.json'])
        self.assertTrue(receipt['requested'])
