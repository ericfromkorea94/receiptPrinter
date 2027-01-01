import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'worker'))
from keep_sync import collect_notes


class KeepSelectionTests(unittest.TestCase):
    def test_missing_label_does_not_import_all_notes(self):
        keep = Mock()
        keep.findLabel.return_value = None
        self.assertEqual(collect_notes(keep, 'jira'), [])
        keep.find.assert_not_called()

    def test_only_active_nonempty_labelled_notes(self):
        keep = Mock()
        keep.find.return_value = [SimpleNamespace(id='1', title='Title', text='Body', deleted=False),
                                  SimpleNamespace(id='2', title='Deleted', text='Body', deleted=True),
                                  SimpleNamespace(id='3', title='', text='', deleted=False)]
        self.assertEqual(collect_notes(keep, 'jira'), [{'id': '1', 'title': 'Title', 'text': 'Body'}])
        keep.find.assert_called_once_with(labels=[keep.findLabel.return_value], archived=False, trashed=False)

    def test_no_label_filter_imports_unlabelled_notes(self):
        keep = Mock()
        keep.find.return_value = [SimpleNamespace(id='plain', title='No label', text='Body', deleted=False)]
        self.assertEqual(collect_notes(keep), [{'id': 'plain', 'title': 'No label', 'text': 'Body'}])
        keep.findLabel.assert_not_called()
        keep.find.assert_called_once_with(archived=False, trashed=False)
