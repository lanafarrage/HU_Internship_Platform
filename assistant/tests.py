from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from accounts.factories import make_student

from .prompts import build_system_prompt
from .services import ask_assistant, plain_text


class PlainTextTests(SimpleTestCase):
    """The chat shows replies as plain text, so Markdown from the AI is cleaned up."""

    def test_bold_and_headings_are_removed(self):
        self.assertEqual(plain_text("## Result\nThere are **2** placements waiting."),
                         "Result\nThere are 2 placements waiting.")

    def test_bullets_code_and_links(self):
        text = "* Open `Approvals`\n* See [the guide](https://hu.edu.lb/guide)"
        self.assertEqual(plain_text(text),
                         "- Open Approvals\n- See the guide (https://hu.edu.lb/guide)")

    def test_tables_become_one_line_per_row(self):
        text = "| Student | Status |\n|---|:---:|\n| Sara | Pending |"
        self.assertEqual(plain_text(text), "Student - Status\nSara - Pending")

    def test_plain_text_and_arithmetic_are_left_alone(self):
        text = "- Data Analyst at Cedar\n- 2*3 = 6 and 5 * 4 = 20"
        self.assertEqual(plain_text(text), text)

    def test_italics_are_removed(self):
        self.assertEqual(plain_text("This is *important* to know."), "This is important to know.")


class SystemPromptTests(TestCase):
    def test_prompt_asks_for_plain_text(self):
        self.assertIn("Write plain text only", build_system_prompt(make_student()))


@override_settings(AI_API_KEY="test-key")
class AskAssistantTests(TestCase):
    def test_reply_is_returned_without_markdown(self):
        reply = SimpleNamespace(content="There are **2** placements waiting.", tool_calls=None)
        client = mock.Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=reply)])
        with mock.patch("assistant.services.get_client", return_value=client):
            answer = ask_assistant(make_student(), "How many placements are waiting?")
        self.assertEqual(answer, "There are 2 placements waiting.")
