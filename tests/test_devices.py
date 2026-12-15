"""DirectShow discovery is read-only. Any selected physical camera is simulated."""
import hashlib
from types import SimpleNamespace
import subprocess
import unittest
from unittest.mock import call, patch

from server import devices as d


USB = r'\\?\usb#vid_0123&pid_abcd#example'
INTERNAL = r'\\?\acpi#VEN_EXAMPLE#1'
CAMERA_ID = hashlib.sha256(USB.casefold().encode('utf-8')).hexdigest()
ROW = '会议室摄像头\t' + USB + '\n'


class InputTests(unittest.TestCase):
    def test_real_inventory_has_only_safe_labels_and_hashes(self):
        cameras = d.list_cameras()
        for camera in cameras:
            self.assertEqual(set(camera), {'id', 'name'})
            self.assertRegex(camera['id'], r'^[0-9a-f]{64}$')
            self.assertNotRegex(camera['name'], d._VIRTUAL)

    def test_list_does_not_activate_sources(self):
        with patch.object(d.subprocess, 'run', return_value=SimpleNamespace(
                returncode=0, stdout=ROW.encode('utf-8'))) as run:
            self.assertEqual(d.list_cameras(), [{'id': CAMERA_ID, 'name': '会议室摄像头'}])
            self.assertEqual(run.call_args.args[0][-1], '--list')
            self.assertEqual(run.call_args.kwargs['input'], b'')

    def test_virtual_software_and_incomplete_entries_are_excluded(self):
        rows = ROW + 'Internal\t' + INTERNAL + '\n'
        for n, label in enumerate(['RoleChange Camera', 'AI Live Camera', 'WebcastMate VirtualCamera',
                                   'OBS Camera', 'UnityCapture', '虚拟摄像头', 'Snap Camera']):
            rows += f'{label}\t{USB}{n}\n'
        rows += 'Software\t\\\\?\\swd#foo\nAlias\tanything:output\nNo path\t\n'
        with patch.object(d, '_run_helper', return_value=rows):
            self.assertEqual([c['name'] for c in d.list_cameras()], ['会议室摄像头', 'Internal'])

    def test_ambiguous_names_or_paths_are_not_selectable(self):
        for duplicate in ['会议室摄像头\t' + INTERNAL, '会议室摄像头\t', 'Duplicate\t' + USB]:
            with patch.object(d, '_run_helper', return_value=ROW + duplicate + '\n'):
                self.assertEqual(d.list_cameras(), [])
                with self.assertRaises(d.DeviceError):
                    d.require_camera(CAMERA_ID)

    def test_never_select_a_different_camera(self):
        with patch.object(d, '_run_helper', return_value='Other\t' + INTERNAL + '\n') as run:
            with self.assertRaisesRegex(d.DeviceError, '断开'):
                d.preflight_camera(CAMERA_ID)
            run.assert_called_once_with()

    def test_start_binds_only_the_selected_path_and_checks_it_again(self):
        with patch.object(d, '_run_helper', side_effect=[ROW, '', ROW]) as run:
            self.assertEqual(d.preflight_camera(CAMERA_ID), '会议室摄像头')
            self.assertEqual(run.call_args_list, [call(), call(USB), call()])
        with patch.object(d, '_run_helper', side_effect=[ROW, '', '']):
            with self.assertRaisesRegex(d.DeviceError, '断开'):
                d.preflight_camera(CAMERA_ID)

    def test_busy_timeout_denied_and_no_driver_do_not_expose_device_ids(self):
        for code, message in [(3, '拒绝'), (4, '占用'), (5, '未返回'), (6, '驱动')]:
            failure = SimpleNamespace(returncode=code, stderr=b'not-for-display')
            with patch.object(d.subprocess, 'run', return_value=failure) as run:
                with self.assertRaisesRegex(d.DeviceError, message) as caught:
                    d._run_helper(USB)
                self.assertNotIn(USB, str(caught.exception))
                self.assertEqual(run.call_args.args[0][-1], '--check')
                self.assertEqual(run.call_args.kwargs['input'], USB.encode('utf-8'))
        with patch.object(d.subprocess, 'run', side_effect=subprocess.TimeoutExpired('private', 9)):
            with self.assertRaisesRegex(d.DeviceError, '未返回'):
                d._run_helper(USB)


def registration(slot, name):
    key = d._CLASS % (0x10 + slot + bool(slot))
    guid = key.split('\\', 1)[1]
    item = d._CATEGORY + guid
    return {
        (key, ''): name, (item, 'DevicePath'): 'rolechange:camera',
        (item, 'FriendlyName'): name, (item, 'CLSID'): guid,
        (item, 'FilterData'): b'fake',
        (key + r'\InprocServer32', ''): str(d._HELPER.with_name('UnityCaptureFilter64.dll')),
    }


def read_from(entries):
    def read(key, field=''):
        if (key, field) not in entries:
            raise FileNotFoundError()
        return entries[key, field]
    return read


class OutputTests(unittest.TestCase):
    def test_known_product_outputs_never_probe_their_files(self):
        with patch.object(d, '_read', side_effect=read_from(registration(0, 'Other app (UnityCapture)'))), \
             patch.object(d, '_valid_filter') as valid:
            self.assertEqual(d.list_outputs(), [])
            self.assertFalse(d.output_status()['installed'])
            valid.assert_not_called()

    def test_priority_and_explicit_selection(self):
        entries = registration(0, 'Unity Video Capture') | registration(8, d.OUTPUT_NAME)
        with patch.object(d, '_read', side_effect=read_from(entries)), \
             patch.object(d, '_sender_present', return_value=False):
            self.assertEqual(d.list_outputs(), [d.OUTPUT_NAME, 'Unity Video Capture'])
            self.assertEqual(d.require_output('Unity Video Capture'), 'Unity Video Capture')
            with self.assertRaises(d.DeviceError):
                d.require_output('Missing')
            with self.assertRaises(d.DeviceError):
                d.require_output('')

    def test_refuse_busy_output(self):
        with patch.object(d, '_registered', return_value={d.OUTPUT_NAME: 8}), \
             patch.object(d, '_sender_present', return_value=True) as sender:
            with self.assertRaisesRegex(d.DeviceError, '占用'):
                d.require_output(d.OUTPUT_NAME)
            sender.assert_called_once_with(8)

    def test_conflicting_or_damaged_registration_is_not_available(self):
        entries = registration(8, d.OUTPUT_NAME)
        for duplicate in (True, False):
            view = entries | (registration(0, d.OUTPUT_NAME) if duplicate else {})
            if not duplicate:
                view[d._CLASS % 0x19 + r'\InprocServer32', ''] = str(d._HELPER)
            with patch.object(d, '_read', side_effect=read_from(view)):
                self.assertEqual(d.list_outputs(), [])


if __name__ == '__main__':
    unittest.main()
