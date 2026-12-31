import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import durable_io


class DirectoryFsyncTests(unittest.TestCase):
    def test_fsyncs_existing_directory_on_supported_platform(self):
        with tempfile.TemporaryDirectory() as directory:
            result = durable_io.fsync_directory(directory)

        if durable_io.os.name == "nt":
            self.assertFalse(result)
        else:
            self.assertTrue(result)

    def test_unsupported_directory_fsync_is_reported_without_masking_write(self):
        with patch("durable_io.os.open", side_effect=OSError(errno.EINVAL, "unsupported")):
            self.assertFalse(durable_io.fsync_directory("."))

    def test_required_directory_fsync_fails_closed_on_windows(self):
        with patch("durable_io.os.name", "nt"):
            with self.assertRaisesRegex(OSError, "unavailable on Windows"):
                durable_io.fsync_directory(".", required=True)

    def test_required_directory_fsync_fails_closed_when_unsupported(self):
        with patch("durable_io.os.open", side_effect=OSError(errno.EINVAL, "unsupported")):
            with self.assertRaisesRegex(OSError, "refusing to claim durable state"):
                durable_io.fsync_directory(".", required=True)

    def test_unexpected_directory_io_error_is_propagated(self):
        with patch("durable_io.os.open", side_effect=OSError(errno.EIO, "disk error")):
            with self.assertRaises(OSError) as context:
                durable_io.fsync_directory(".")

        self.assertEqual(context.exception.errno, errno.EIO)

    def test_closes_directory_descriptor_after_fsync(self):
        with tempfile.TemporaryDirectory() as directory:
            real_open = durable_io.os.open
            real_close = durable_io.os.close
            opened_descriptors = []

            def tracked_open(*args):
                descriptor = real_open(*args)
                opened_descriptors.append(descriptor)
                return descriptor

            with patch("durable_io.os.open", side_effect=tracked_open):
                with patch("durable_io.os.close", wraps=real_close) as close_mock:
                    durable_io.fsync_directory(directory)

            if durable_io.os.name != "nt":
                self.assertEqual(len(opened_descriptors), 1)
                self.assertEqual(close_mock.call_count, 1)
                self.assertEqual(close_mock.call_args.args[0], opened_descriptors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
