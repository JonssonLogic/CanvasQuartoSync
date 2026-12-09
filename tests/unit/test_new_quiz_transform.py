"""Tests for NewQuizHandler._transform_question() — question type mapping."""

import uuid
from unittest.mock import patch

import pytest

from handlers.new_quiz_handler import NewQuizHandler


handler = NewQuizHandler()


class TestMultipleChoice:

    def test_basic_transform(self):
        q = {
            "question_name": "Q1",
            "question_type": "multiple_choice_question",
            "question_text": "Pick one",
            "points_possible": 2,
            "answers": [
                {"answer_text": "A", "answer_weight": 100},
                {"answer_text": "B", "answer_weight": 0},
            ],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["interaction_type_slug"] == "choice"
        assert result["entry"]["scoring_algorithm"] == "Equivalence"
        assert result["points_possible"] == 2.0
        choices = result["entry"]["interaction_data"]["choices"]
        assert len(choices) == 2
        # The correct answer's ID should be in scoring_data
        correct_id = result["entry"]["scoring_data"]["value"]
        assert correct_id == choices[0]["id"]

    def test_position_set(self):
        q = {
            "question_name": "Q5",
            "question_type": "multiple_choice_question",
            "answers": [{"answer_text": "A", "answer_weight": 100}],
        }
        result = handler._transform_question(q, 5)
        assert result["position"] == 5

    def test_default_points(self):
        q = {
            "question_name": "Q1",
            "question_type": "multiple_choice_question",
            "answers": [{"answer_text": "A", "answer_weight": 100}],
        }
        result = handler._transform_question(q, 1)
        assert result["points_possible"] == 1.0


class TestTrueFalse:

    def test_true_correct(self):
        q = {
            "question_name": "TF1",
            "question_type": "true_false_question",
            "question_text": "Is sky blue?",
            "answers": [
                {"answer_text": "True", "answer_weight": 100},
                {"answer_text": "False", "answer_weight": 0},
            ],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["interaction_type_slug"] == "true-false"
        assert result["entry"]["scoring_algorithm"] == "Equivalence"
        assert result["entry"]["scoring_data"]["value"] is True

    def test_false_correct(self):
        q = {
            "question_name": "TF2",
            "question_type": "true_false_question",
            "answers": [
                {"answer_text": "True", "answer_weight": 0},
                {"answer_text": "False", "answer_weight": 100},
            ],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["scoring_data"]["value"] is False

    @staticmethod
    def _rendered(correct, wrong, correct_first=True):
        """Answers as they are after rendering: answer_html, no answer_text."""
        a = {"answer_html": f"<p>{correct}</p>", "answer_weight": 100}
        b = {"answer_html": f"<p>{wrong}</p>", "answer_weight": 0}
        return {"question_name": "TF", "question_type": "true_false_question",
                "answers": [a, b] if correct_first else [b, a]}

    def test_true_survives_rendering(self):
        """Every true/false question reached Canvas as False: rendering removes
        answer_text, and the value was read from answer_text only."""
        q = self._rendered("True", "False")
        assert handler._transform_question(q, 1)["entry"]["scoring_data"]["value"] is True

    def test_false_survives_rendering(self):
        q = self._rendered("False", "True", correct_first=False)
        assert handler._transform_question(q, 1)["entry"]["scoring_data"]["value"] is False

    @pytest.mark.parametrize("word, value", [("Sant", True), ("Rätt", True), ("Falskt", False),
                                             ("Fel", False), ("true.", True)])
    def test_swedish_and_punctuation(self, word, value):
        q = self._rendered(word, "x")
        assert handler._transform_question(q, 1)["entry"]["scoring_data"]["value"] is value

    def test_an_unknown_word_is_logged(self, caplog):
        q = self._rendered("Correct", "Wrong")
        with caplog.at_level("WARNING"):
            assert handler._transform_question(q, 1)["entry"]["scoring_data"]["value"] is False
        assert "neither True nor False" in caplog.text

    def test_the_parsed_and_rendered_fixture(self):
        """The fixture question from the E2E course, as the sync hands it over."""
        from handlers.qmd_quiz_parser import parse_qmd_quiz
        with open("tests/fixtures/e2e_content/03_Beam Bending/01_Concept_Quiz.qmd", encoding="utf-8") as f:
            parsed = parse_qmd_quiz(f.read())
        questions = parsed[1] if isinstance(parsed, tuple) else parsed["questions"]
        q, = [q for q in questions if q["question_type"] == "true_false_question"]
        for ans in q["answers"]:                       # what _render_qmd_questions does
            ans["answer_html"] = f"<p>{ans.pop('answer_text')}</p>"
        assert handler._transform_question(q, 1)["entry"]["scoring_data"]["value"] is True


class TestMultiAnswer:

    def test_multiple_correct(self):
        q = {
            "question_name": "MA1",
            "question_type": "multiple_answers_question",
            "answers": [
                {"answer_text": "A", "answer_weight": 100},
                {"answer_text": "B", "answer_weight": 100},
                {"answer_text": "C", "answer_weight": 0},
            ],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["interaction_type_slug"] == "multi-answer"
        assert result["entry"]["scoring_algorithm"] == "AllOrNothing"
        correct_ids = result["entry"]["scoring_data"]["value"]
        assert len(correct_ids) == 2


class TestNumeric:

    def test_margin_of_error(self):
        q = {
            "question_name": "N1",
            "question_type": "numeric_question",
            "answers": [
                {"value": "200", "margin": "5", "margin_type": "percent", "answer_weight": 100},
            ],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["interaction_type_slug"] == "numeric"
        assert result["entry"]["scoring_algorithm"] == "Numeric"
        scoring_values = result["entry"]["scoring_data"]["value"]
        assert len(scoring_values) == 1
        assert scoring_values[0]["type"] == "marginOfError"
        assert scoring_values[0]["value"] == "200"
        assert scoring_values[0]["margin"] == "5"

    def test_range_answer(self):
        q = {
            "question_name": "N2",
            "question_type": "numeric_question",
            "answers": [
                {"start": "10", "end": "20", "answer_weight": 100},
            ],
        }
        result = handler._transform_question(q, 1)
        scoring_values = result["entry"]["scoring_data"]["value"]
        assert scoring_values[0]["type"] == "withinARange"
        assert scoring_values[0]["start"] == "10"
        assert scoring_values[0]["end"] == "20"


class TestFormula:

    def test_formula_structure(self):
        q = {
            "question_name": "F1",
            "question_type": "formula_question",
            "question_text": "Calculate [A]*[B]",
            "formula": "A*B",
            "margin": "2",
            "margin_type": "percent",
            "answer_count": 3,
            "variables": [
                {"name": "A", "min": 1, "max": 10, "precision": 0},
                {"name": "B", "min": 1, "max": 10, "precision": 0},
            ],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["interaction_type_slug"] == "formula"
        assert result["entry"]["scoring_algorithm"] == "Numeric"
        scoring = result["entry"]["scoring_data"]["value"]
        assert scoring["formula"] == "A*B"
        assert len(scoring["generated_solutions"]) == 3
        assert len(scoring["variables"]) == 2


class TestFeedback:

    def test_correct_incorrect_feedback(self):
        q = {
            "question_name": "Q1",
            "question_type": "multiple_choice_question",
            "correct_comments": "Well done!",
            "incorrect_comments": "Try again.",
            "answers": [{"answer_text": "A", "answer_weight": 100}],
        }
        result = handler._transform_question(q, 1)
        assert result["entry"]["feedback"]["correct"] == "Well done!"
        assert result["entry"]["feedback"]["incorrect"] == "Try again."
