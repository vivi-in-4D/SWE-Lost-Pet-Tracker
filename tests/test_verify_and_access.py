"""
unit tests for UC-01 Verify and Access a Pet Report (REQ-01, REQ-02).
test IDs UT-01-xx match tests/test-cases.txt.
"""

import unittest
from datetime import timedelta

import psycopg
from support import DatabaseTest, backend, complete_report, db

ValidationError = backend.ValidationError


class CreateAccountTests(DatabaseTest):
    """UC-01 F1 createAccount(accountNumHash). REQ-01.
    purpose: Checks that a new report gets an account stored only by the hash of its account number, and
        that hashes stay unique.
    """

    def test_a_new_hash_is_accepted(self):
        """UT-01-01
        input: create_account(conn, "hash-new-1")
        expected: Accepted: a new AccountID; the Account row holds hash-new-1
        reveals: Accounts not saved, or the hash stored wrongly
        """
        account_id = backend.create_account(self.conn, "hash-new-1")
        row = db.query(self.conn, "SELECT AccountNumHash FROM Account WHERE AccountID = %s", (account_id,), one=True)
        self.assertEqual(row["accountnumhash"], "hash-new-1")

    def test_a_hash_already_in_use_is_rejected(self):
        """UT-01-02
        input: create_account(conn, "hash-900") twice
        expected: Second call rejected: "That account number is already in use."
        reveals: Two accounts sharing one account number
        """
        backend.create_account(self.conn, "hash-900")
        with self.assertRaisesRegex(ValidationError, "already in use"):
            backend.create_account(self.conn, "hash-900")

    def test_a_missing_hash_is_rejected(self):
        """UT-01-03
        input: create_account(conn, None)
        expected: Rejected: "An account number hash is required."
        reveals: Accounts with no account number
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            backend.create_account(self.conn, None)


class AddEmailTests(DatabaseTest):
    """UC-01 F2 addEmail(emailAddress, visibility). REQ-01.
    purpose: Checks which email addresses and visibility choices an account accepts.
    setup: an account with hash hash-901.
    """

    def setUp(self):
        super().setUp()
        self.account_id = self.make_account()

    def test_a_valid_address_is_accepted(self):
        """UT-01-04
        input: add_email(conn, account, "owner@gsu.edu", "email_only")
        expected: Accepted: the Email row holds owner@gsu.edu
        reveals: Valid addresses refused
        """
        contact_id = backend.add_email(self.conn, self.account_id, "owner@gsu.edu", "email_only")
        row = db.query(self.conn, "SELECT EmailAddress FROM Email WHERE ContactID = %s", (contact_id,), one=True)
        self.assertEqual(row["emailaddress"], "owner@gsu.edu")

    def test_an_address_without_an_at_sign_is_rejected(self):
        """UT-01-05
        input: add_email(conn, account, "owner.gsu.edu", "public")
        expected: Rejected: "Enter an email address like name@example.com."
        reveals: Codes sent to impossible addresses
        """
        with self.assertRaisesRegex(ValidationError, "name@example.com"):
            backend.add_email(self.conn, self.account_id, "owner.gsu.edu", "public")

    def test_an_empty_address_is_rejected(self):
        """UT-01-06
        input: add_email(conn, account, "", "public")
        expected: Rejected: "An email address is required."
        reveals: Accounts with no way to get a code
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            backend.add_email(self.conn, self.account_id, "", "public")

    def test_a_missing_address_is_rejected(self):
        """UT-01-07
        input: add_email(conn, account, None, "public")
        expected: Rejected: "An email address is required."
        reveals: Crash on a missing field
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            backend.add_email(self.conn, self.account_id, None, "public")

    def test_an_address_of_256_characters_is_rejected(self):
        """UT-01-08
        input: add_email(conn, account, 244 a's + "@example.com" (256 characters), "public")
        expected: Rejected: "An email address can be at most 255 characters."
        reveals: Database error on long input
        """
        address = "a" * (256 - len("@example.com")) + "@example.com"
        with self.assertRaisesRegex(ValidationError, "at most 255"):
            backend.add_email(self.conn, self.account_id, address, "public")

    def test_an_unknown_visibility_is_rejected(self):
        """UT-01-09
        input: add_email(conn, account, "owner@gsu.edu", "friends")
        expected: Rejected: "Visibility must be 'public' or 'email_only'."
        reveals: Contacts with an undefined visibility
        """
        with self.assertRaisesRegex(ValidationError, "Visibility"):
            backend.add_email(self.conn, self.account_id, "owner@gsu.edu", "friends")


class SetTwoFactorEmailTests(DatabaseTest):
    """UC-01 F3 setTwoFactorEmail(contactID). REQ-01.
    purpose: Checks that verification codes go to exactly one of the account's own email addresses.
    setup: account hash-901 with the email owner@gsu.edu (email_only).
    """

    def setUp(self):
        super().setUp()
        self.account_id = self.make_account()
        self.email_id = backend.add_email(self.conn, self.account_id, "owner@gsu.edu", "email_only")

    def test_an_email_of_the_account_is_accepted(self):
        """UT-01-10
        input: set_two_factor_email(conn, account, contact of owner@gsu.edu)
        expected: Accepted: two_factor_email returns owner@gsu.edu
        reveals: Codes not sent anywhere
        """
        backend.set_two_factor_email(self.conn, self.account_id, self.email_id)
        self.assertEqual(db.two_factor_email(self.conn, self.account_id)["emailaddress"], "owner@gsu.edu")

    def test_a_phone_contact_is_rejected(self):
        """UT-01-11
        input: set_two_factor_email(conn, account, contact of phone "410-555-0101")
        expected: Rejected: "Codes can only be sent to one of the account's email addresses."
        reveals: Codes sent to a phone number
        """
        phone_id = backend.add_phone(self.conn, self.account_id, "410-555-0101", "email_only")
        with self.assertRaisesRegex(ValidationError, "email addresses"):
            backend.set_two_factor_email(self.conn, self.account_id, phone_id)

    def test_a_contact_that_does_not_exist_is_rejected(self):
        """UT-01-12
        input: set_two_factor_email(conn, account, 99999)
        expected: Rejected: "Codes can only be sent to one of the account's email addresses."
        reveals: Codes sent to another account's address
        """
        with self.assertRaisesRegex(ValidationError, "email addresses"):
            backend.set_two_factor_email(self.conn, self.account_id, 99999)

    def test_a_second_verification_email_is_rejected(self):
        """UT-01-13
        input: set_two_factor_email(conn, account, contact of owner@gsu.edu) twice
        expected: Second call rejected: "This account already has a verification email."
        reveals: Codes split across several addresses
        """
        backend.set_two_factor_email(self.conn, self.account_id, self.email_id)
        with self.assertRaisesRegex(ValidationError, "already has a verification email"):
            backend.set_two_factor_email(self.conn, self.account_id, self.email_id)


class IssueAuthCodeTests(DatabaseTest):
    """UC-01 F4 issueAuthCode(codeHash, usedAt). REQ-02.
    purpose: Checks that the hash of an emailed code is stored, and that a code cannot be used before it
        was made.
    setup: account hash-901.
    """

    def setUp(self):
        super().setUp()
        self.account_id = self.make_account()
        self.now = db.query(self.conn, "SELECT now() AS now", one=True)["now"]

    def test_an_unused_code_is_stored(self):
        """UT-01-14
        input: issue_auth_code(conn, account, "code-x")
        expected: Accepted: the AuthCode row holds code-x with UsedAt empty
        reveals: Codes not saved, so no one can sign in
        """
        code_id = backend.issue_auth_code(self.conn, self.account_id, "code-x")
        row = db.query(self.conn, "SELECT CodeHash, UsedAt FROM AuthCode WHERE CodeID = %s", (code_id,), one=True)
        self.assertEqual((row["codehash"], row["usedat"]), ("code-x", None))

    def test_a_missing_code_hash_is_rejected(self):
        """UT-01-15
        input: issue_auth_code(conn, account, None)
        expected: Rejected: "A code hash is required."
        reveals: Codes that match anything
        """
        with self.assertRaisesRegex(ValidationError, "required"):
            backend.issue_auth_code(self.conn, self.account_id, None)

    def test_a_code_used_the_moment_it_was_made_is_accepted(self):
        """UT-01-16
        input: issue_auth_code(conn, account, "code-z", used_at = the moment it is made)
        expected: Accepted (boundary: UsedAt = CreatedAt)
        reveals: Boundary of the UsedAt check written wrongly
        """
        code_id = backend.issue_auth_code(self.conn, self.account_id, "code-z", used_at=self.now)
        self.assertIsNotNone(code_id)

    def test_a_code_used_before_it_was_made_is_rejected(self):
        """UT-01-17
        input: issue_auth_code(conn, account, "code-y", used_at = 1 minute before it is made)
        expected: Rejected by the database's check (CheckViolation)
        reveals: Impossible use times stored
        """
        with self.assertRaises(psycopg.errors.CheckViolation):
            backend.issue_auth_code(self.conn, self.account_id, "code-y", used_at=self.now - timedelta(minutes=1))


class VerifyAuthCodeTests(DatabaseTest):
    """UC-01 F5 verifyAuthCode(code, ageMinutes). REQ-01, REQ-02.
    purpose: Checks that only the account's newest, unused, unexpired code activates the report and
        verifies the email. Depends on UT-01-01, UT-01-04, UT-01-10, UT-01-14 and UT-02-01.
    setup: account hash-901 with the verification email owner@gsu.edu and an unverified lost report.
    """

    def setUp(self):
        super().setUp()
        self.account_id, _ = self.make_account_with_email()
        backend.submit_report(self.conn, self.account_id, "lost", complete_report())

    def issue_code(self, code, age_minutes, account_id=None):
        """store code for an account, made age_minutes ago"""
        account_id = account_id or self.account_id
        code_id = backend.issue_auth_code(self.conn, account_id, backend.hash_code(account_id, code))
        db.query(
            self.conn,
            "UPDATE AuthCode SET CreatedAt = now() - %s * interval '1 minute' WHERE CodeID = %s",
            (age_minutes, code_id),
        )

    def test_a_fresh_correct_code_activates_the_report(self):
        """UT-01-18
        input: verify_auth_code(conn, account, "482913"), code made 5 minutes ago
        expected: true; the report becomes active and the email is marked verified
        reveals: Correct codes refused, or reports staying hidden
        """
        self.issue_code("482913", age_minutes=5)
        self.assertTrue(backend.verify_auth_code(self.conn, self.account_id, "482913"))
        self.assertEqual(self.post_status(self.account_id), "active")
        self.assertIsNotNone(db.two_factor_email(self.conn, self.account_id)["verifiedat"])

    def test_a_code_exactly_15_minutes_old_is_accepted(self):
        """UT-01-19
        input: verify_auth_code(conn, account, "482913"), code made 15 minutes ago
        expected: true (boundary: exactly the lifetime)
        reveals: Off-by-one at the code lifetime
        """
        self.issue_code("482913", age_minutes=15)
        self.assertTrue(backend.verify_auth_code(self.conn, self.account_id, "482913"))

    def test_a_code_16_minutes_old_is_rejected(self):
        """UT-01-20
        input: verify_auth_code(conn, account, "482913"), code made 16 minutes ago
        expected: false; the report stays unverified
        reveals: Expired codes still working
        """
        self.issue_code("482913", age_minutes=16)
        self.assertFalse(backend.verify_auth_code(self.conn, self.account_id, "482913"))
        self.assertEqual(self.post_status(self.account_id), "unverified")

    def test_a_wrong_code_leaves_the_report_unverified(self):
        """UT-01-21
        input: verify_auth_code(conn, account, "000000"), real code 482913 made 5 minutes ago
        expected: false; the report stays unverified
        reveals: Any code accepted
        """
        self.issue_code("482913", age_minutes=5)
        self.assertFalse(backend.verify_auth_code(self.conn, self.account_id, "000000"))
        self.assertEqual(self.post_status(self.account_id), "unverified")

    def test_another_accounts_code_is_rejected(self):
        """UT-01-22
        input: verify_auth_code(conn, account, "482913"), where 482913 belongs to account hash-902
        expected: false
        reveals: One account's code opening another account
        """
        other_account, _ = self.make_account_with_email("hash-902", "finder@gsu.edu")
        self.issue_code("482913", age_minutes=5, account_id=other_account)
        self.issue_code("111111", age_minutes=5)
        self.assertFalse(backend.verify_auth_code(self.conn, self.account_id, "482913"))

    def test_a_code_cannot_be_used_twice(self):
        """UT-01-23
        input: verify_auth_code(conn, account, "482913") twice
        expected: First true, second false
        reveals: Codes reusable after sign-in
        """
        self.issue_code("482913", age_minutes=5)
        self.assertTrue(backend.verify_auth_code(self.conn, self.account_id, "482913"))
        self.assertFalse(backend.verify_auth_code(self.conn, self.account_id, "482913"))

    def test_five_wrong_guesses_retire_the_code(self):
        """UT-01-24
        input: verify_auth_code with "000000" five times, then "482913"
        expected: false: five wrong guesses retire the code
        reveals: Codes open to guessing
        """
        self.issue_code("482913", age_minutes=5)
        for _ in range(backend.MAX_WRONG_GUESSES):
            backend.verify_auth_code(self.conn, self.account_id, "000000")
        self.assertFalse(backend.verify_auth_code(self.conn, self.account_id, "482913"))


if __name__ == "__main__":
    unittest.main()
