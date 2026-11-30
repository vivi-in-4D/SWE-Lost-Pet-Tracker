"""
writes tests/test-cases.txt from the tests' docstrings: the list of all test cases, one A5
template per test, and the bugs found. run it after changing a test:

    python tests/write_test_cases.py
"""

import ast
import textwrap
from pathlib import Path

TESTS_FOLDER = Path(__file__).resolve().parent
OUTPUT = TESTS_FOLDER / "test-cases.txt"
TEST_FILES = ("test_verify_and_access.py", "test_report_lost_pet.py", "test_site.py", "test_matching.py")
WIDTH = 100
LABEL_WIDTH = 33

PLATFORM = "Windows 10 or Ubuntu, Python 3.11 or newer"
DATABASE = ("PostgreSQL 18, with the separate database lostpet_test built from lost-pet-database.sql "
            "(the same tables as the real database).")
ENVIRONMENTS = {
    "DatabaseTest": f"{PLATFORM}, {DATABASE} The tables start empty, and the test runs in its own "
                    "transaction, undone at the end.",
    "SiteTest": f"{PLATFORM}, {DATABASE} The tables are emptied before the test, which uses the website's "
                "routes through FastAPI's test client. Emails are kept by the test, never sent.",
    "unittest.TestCase": f"{PLATFORM}. No database.",
}
SETUP_STEPS = {
    "DatabaseTest": "setUp connects to lostpet_test and adds the rows in the setup above.",
    "SiteTest": "setUp empties the tables and makes the setup reports through the website.",
    "unittest.TestCase": "setUp makes the objects the test needs.",
}

# (bug, the test that uncovered it, description, action taken to fix it)
BUGS = [
    (
        "Gmail sign-in failed with \"Connection unexpectedly closed\"",
        "Manual test: starting server.py in smtp mode with Gmail",
        "Python's mail library retried a second login method after Gmail refused the password, "
        "and Gmail hung up, hiding the real error",
        "Log in with one method only, so Gmail's own message shows",
    ),
    (
        "Match emails showed breeds as \"bull, pit\"",
        "Manual test: reading a match email for a pit bull (UC-07)",
        "Breeds were split into words and compared as word sets",
        "Compare whole breed names, weighted by the AI's percentages",
    ),
    (
        "Boston Terrier and Bull Terrier counted as a partial breed match",
        "Code review while fixing the bug above",
        "They share the word \"terrier\"",
        "Same fix as above",
    ),
    (
        "\"Both reports are for a other.\"",
        "Integration check: matching two reports with the species \"other\"",
        "The species \"other\" was used directly in the sentence",
        "Say \"an animal\" (the sentence was later removed from the reasons)",
    ),
    (
        "Photo descriptions named one breed as fact when the AI was unsure",
        "Manual test: reading match emails for a dog the AI was unsure about",
        "Only the AI's top guess was used",
        "Describe the pet as one of the three likeliest breeds",
    ),
    (
        "A suggestion box showed the report form's submit errors",
        "Manual browser test: submitting the form after a breed suggestion",
        "Both boxes used the same message class",
        "Suggestion boxes have their own class",
    ),
    (
        "Ctrl+C at a password prompt printed a traceback",
        "Manual test: stopping the server at the password prompt",
        "KeyboardInterrupt was not handled",
        "Print \"Stopped.\" and exit",
    ),
    (
        "The edit form showed long decimals for the location",
        "Manual browser test: opening the My report edit form",
        "The stored number was shown unrounded",
        "Round to 5 decimal places",
    ),
    (
        "The same photo and species rated 65% and never became a match",
        "Manual test: a lost report using a found report's photo (UC-05); now MT-02, MT-04 and MT-06",
        "The found report was dated before the lost one, so matching skipped it while Browse did not; "
        "\"Mixed Breed\" counted as a breed; two colors against one counted as half a match",
        "One shared comparison that ignores date order, treats vague breeds as unknown and compares the shorter color list",
    ),
    (
        "A report title with an emoji made sign-in fail",
        "Edge-case test: report titled \"Found 🐶 near the park ✨\"; now IT-07 and IT-43",
        "Printing the email to a Windows console that cannot show emoji raised an error",
        "Print \"?\" for characters the console cannot show",
    ),
    (
        "A text file named .jpg, or a cut-off JPEG, was accepted as a photo",
        "Edge-case test: uploading a renamed text file and a cut-off JPEG; now IT-10 and IT-11",
        "Only the file name ending was checked",
        "Open and fully read every photo, and check its format and size",
    ),
    (
        "A report with the type \"stolen\" was saved as a lost pet",
        "Edge-case test: the report type \"stolen\"; now IT-05",
        "The server treated anything other than \"found\" as lost",
        "Refuse any type other than lost or found",
    ),
    (
        "Searching for \"grey\" found no gray pets",
        "Edge-case test: Browse with the color GREY; now IT-20",
        "The color filter matched exact words only",
        "Search every word for the same color",
    ),
    (
        "The sex \"neutered\" gave \"Sex can be at most 7 characters.\"",
        "UT-02-31",
        "The length check ran before the check of allowed values",
        "Allow longer input, so the allowed-values check gives the message",
    ),
    (
        "Scoring a match crashed after the reasons were reworded",
        "Unit check of compareReports with fixed AI scores; now MT-01",
        "A loop variable named reason hid the new reason() function",
        "Rename the loop variable",
    ),
]


def read_tests(file_name):
    """each test in a file as a dict of its class and docstring parts, in file order"""
    tree = ast.parse((TESTS_FOLDER / file_name).read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue

        base = ast.unparse(node.bases[0])
        heading, details = split_docstring(ast.get_docstring(node))
        for item in node.body:
            if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                test_id, parts = split_docstring(ast.get_docstring(item))
                yield {
                    "id": test_id,
                    "name": f"{file_name.removesuffix('.py')}.{node.name}.{item.name}",
                    "method": item.name,
                    "heading": heading,
                    "base": base,
                    **details,
                    **parts,
                }


def split_docstring(docstring):
    """the first line, and the "key: value" parts as a dict. a value can wrap onto more lines."""
    first, *rest = docstring.splitlines()
    parts = {}
    key = None
    for line in rest:
        line = line.strip()
        if line.split(": ")[0] in ("purpose", "setup", "input", "expected", "reveals"):
            key, _, value = line.partition(": ")
            parts[key] = value
        elif key and line:
            parts[key] += " " + line
    return first.strip(), parts


def field(label, text):
    """such as "Test ID:              UT-01-01", wrapped under its own column"""
    return textwrap.fill(
        text, WIDTH, initial_indent=f"  {label + ':':<{LABEL_WIDTH}}", subsequent_indent=" " * (LABEL_WIDTH + 2),
        break_on_hyphens=False,
    )


def template(test):
    environment = ENVIRONMENTS[test["base"]] + (" Setup: " + test["setup"] if test.get("setup") else "")
    steps = (
        f"1. From the repository folder, run: python -m unittest discover tests -k {test['method']} "
        f"(with the virtual environment's Python). 2. {SETUP_STEPS[test['base']]} "
        "3. The test makes the call or request in Test Input. "
        "4. It checks the answer, message or stored data against Expected Result."
    )
    title = f"{test['id']}  {test['method'].removeprefix('test_').replace('_', ' ')}"
    return "\n".join([
        title,
        "-" * len(title),
        field("Test ID", test["id"]),
        field("Purpose of Test", f"{test['heading']} {test['purpose']}"),
        field("Test Environment", environment),
        field("Test Steps", steps),
        field("Test Input", test["input"]),
        field("Expected Result", test["expected"]),
        field("Likely Problems/Bugs Revealed", test["reveals"]),
    ])


def main():
    tests = [test for file_name in TEST_FILES for test in read_tests(file_name)]

    lines = [
        "TEST CASES",
        "==========",
        "",
        textwrap.fill(
            "UT tests are unit tests of the two main use cases, UC-01 Verify and Access a Pet Report and "
            "UC-02 Report a Lost Pet, following the test cases in the report. IT tests check the whole "
            "system through the website. MT tests check matching. This file is made from the tests' "
            "docstrings by tests/write_test_cases.py.", WIDTH,
        ),
        "",
        "Run every test from the repository folder. The database password is asked once:",
        "",
        "    pet-tracker\\back-end\\.venv\\Scripts\\python -m unittest discover tests -v    (Windows)",
        "    pet-tracker/back-end/.venv/bin/python -m unittest discover tests -v        (Linux)",
        "",
        "",
        f"ALL TEST CASES ({len(tests)})",
        "-" * len(f"ALL TEST CASES ({len(tests)})"),
    ]
    for test in tests:
        lines.append(f"{test['id']:<10}{test['name']}")
        lines.append(textwrap.fill(test["expected"], WIDTH, initial_indent=" " * 10, subsequent_indent=" " * 10))

    lines += ["", "", "TEST CASE TEMPLATES", "-------------------"]
    for test in tests:
        lines += ["", template(test)]

    lines += ["", "", f"BUGS FOUND ({len(BUGS)})", "-" * len(f"BUGS FOUND ({len(BUGS)})")]
    for number, (bug, found_by, description, action) in enumerate(BUGS, start=1):
        lines += [
            "",
            field(f"Bug {number}", bug),
            field("The test that uncovered it", found_by),
            field("Description of the bug", description),
            field("Action taken to fix it", action),
        ]

    OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT.name}: {len(tests)} tests and {len(BUGS)} bugs.")


if __name__ == "__main__":
    main()
