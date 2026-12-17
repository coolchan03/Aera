import hashlib
import unittest

from aera.attachments import AttachmentSet, AttachmentError


class AttachmentTests(unittest.TestCase):
    def test_multiple_attachments_per_transaction_keep_hash_name_and_size(self):
        s = AttachmentSet("T1").add("a1", "receipt.pdf", b"receipt bytes").add("a2", "check.png", b"image bytes")
        self.assertEqual([a.attachment_id for a in s.attachments], ["a1", "a2"])
        self.assertEqual(s.attachments[0].sha256, hashlib.sha256(b"receipt bytes").hexdigest())
        self.assertEqual(s.attachments[0].size, len(b"receipt bytes"))

    def test_verify_passes_for_unchanged_content(self):
        s = AttachmentSet("T1").add("a1", "receipt.pdf", b"receipt bytes")
        self.assertTrue(s.verify("a1", b"receipt bytes"))

    def test_verify_fails_when_content_is_altered(self):
        s = AttachmentSet("T1").add("a1", "receipt.pdf", b"receipt bytes")
        self.assertFalse(s.verify("a1", b"receipt bytez"))

    def test_same_content_attached_twice_is_rejected_as_duplicate(self):
        s = AttachmentSet("T1").add("a1", "receipt.pdf", b"same")
        with self.assertRaises(AttachmentError):
            s.add("a2", "copy.pdf", b"same")

    def test_reusing_an_attachment_id_is_rejected(self):
        s = AttachmentSet("T1").add("a1", "x.pdf", b"one")
        with self.assertRaises(AttachmentError):
            s.add("a1", "y.pdf", b"two")

    def test_unknown_attachment_cannot_be_verified(self):
        with self.assertRaises(AttachmentError):
            AttachmentSet("T1").verify("nope", b"")

    def test_empty_content_and_unsafe_names_are_rejected(self):
        for name, data in (("x.pdf", b""), ("../x.pdf", b"d"), ("a/b.pdf", b"d"), ("", b"d")):
            with self.subTest(name=name, size=len(data)), self.assertRaises(AttachmentError):
                AttachmentSet("T1").add("a1", name, data)

    def test_add_returns_a_new_set_and_leaves_the_original_unchanged(self):
        base = AttachmentSet("T1")
        base.add("a1", "x.pdf", b"one")
        self.assertEqual(base.attachments, ())


if __name__ == "__main__":
    unittest.main()
