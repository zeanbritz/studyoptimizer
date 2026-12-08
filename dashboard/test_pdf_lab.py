import json
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from pypdf import PdfWriter
from PIL import Image, ImageDraw
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from learning.models import (
    BulletList, Comparison, ComparisonCell, ComparisonColumn, ComparisonRow,
    Definition, Formula, FormulaVariable, KnowledgeUnit, Note, StepItem,
    StepList, Subject,
)

from .definition_detection import find_definition_candidates
from .formula_detection import (
    equation_to_structure, find_formula_candidates, pasted_equation_to_structure,
)
from .models import StudyAvailability, SubjectTextbook
from .pdf_lab_session import SESSION_KEY
from .pdf_image_ocr import scan_page_images
from .structured_detection import (
    find_comparison_candidates, find_list_candidates,
    find_note_candidates, find_step_candidates, group_comparisons,
)


class DefinitionDetectionTests(SimpleTestCase):
    def test_explicit_colon_and_label_patterns(self):
        text = (
            "Definitions\n"
            "Photosynthesis: The process by which plants turn light into energy.\n"
            "Definition 2.1 Velocity: The speed of an object in a particular direction."
        )
        candidates = find_definition_candidates(text, 7)
        self.assertEqual([item["term"] for item in candidates], ["Photosynthesis", "Velocity"])
        self.assertEqual([item["page"] for item in candidates], [7, 7])
        self.assertTrue(all(item["confidence"] == "strong" for item in candidates))

    def test_heading_and_sentence_patterns(self):
        heading = find_definition_candidates(
            "Definition\nGravity\nThe attractive force between objects with mass.", 2
        )
        sentence = find_definition_candidates(
            "Osmosis is the movement of water across a selectively permeable membrane.", 3
        )
        self.assertEqual(heading[0]["term"], "Gravity")
        self.assertEqual(heading[0]["confidence"], "strong")
        self.assertEqual(sentence[0]["term"], "Osmosis")
        self.assertEqual(sentence[0]["confidence"], "possible")

    def test_does_not_treat_common_headings_as_definitions(self):
        self.assertEqual(
            find_definition_candidates(
                "Chapter 1: An introduction to the theory of motion and energy.\n"
                "Example 2: A complete worked solution for the student to follow.", 1
            ),
            [],
        )

    def test_does_not_treat_formula_guidance_or_equations_as_definitions(self):
        text = (
            "First pass: understand measurement, attribution and appraisal.\n"
            "TL;DR: Measures relative wealth growth rather than the simple return difference.\n"
            "Interpretation: Positive means outperformance; negative means underperformance.\n"
            "Exam trap: Arithmetic effects require smoothing across several periods.\n"
            "A = P - B; S = B - M; P = M + S + A\n"
            "When holdings are unavailable, model error can become material.\n"
            "Return not explained by the factors is treated as residual return.\n"
            "Macro attribution: Evaluates the asset owner's strategic allocation decisions."
        )
        candidates = find_definition_candidates(text, 5)
        self.assertEqual([item["term"] for item in candidates], ["Macro attribution"])

    def test_term_and_meaning_table_rows_become_definitions(self):
        table = (
            "Key terminology\n"
            "Term                         Meaning\n"
            "Agency conflict              A conflict that arises when an agent's interests differ from a principal's interests.\n"
            "Principal                    A party that delegates authority to another party to act on its behalf.\n"
        )
        candidates = find_definition_candidates(table, 4)
        self.assertEqual(
            [candidate["term"] for candidate in candidates],
            ["Agency conflict", "Principal"],
        )
        self.assertTrue(all(candidate["confidence"] == "strong" for candidate in candidates))

    def test_slide_metadata_and_callouts_stay_out_of_definitions(self):
        self.assertEqual(find_definition_candidates(
            "ENG100: Core scientific measurements\nPresenter: Course teaching team\nDate: 2026/01/01", 1
        ), [])
        candidates = find_definition_candidates(
            "Measurement Biases\n"
            "Gravity Bias\n    \u2022 Relying on weight as the only measurement.\n"
            "Pressure is critical to reproducing the result.\n"
            "Exam Tip: Check the pressure before comparing recordings.\n"
            "Step 1: Calculate the pressure from the following values.\n"
            "Implication: Results from the chambers cannot be directly compared.",
            2,
        )
        self.assertEqual([candidate["term"] for candidate in candidates], ["Gravity Bias"])

    def test_taught_headings_and_worked_inputs_stay_distinct(self):
        lessons = (
            "6.1 Term Premium\n"
            "Compensation for holding long-duration bonds.\n"
            "Credit Premium\n"
            "Compensation for default risk.\n"
            "Conclusion:\n"
            "• Expected total risk premium: 1.10% (110 bp)\n"
        )
        candidates = find_definition_candidates(lessons, 11)
        self.assertEqual([item["term"] for item in candidates], ["Term Premium", "Credit Premium"])
        exercise = (
            "Activity 02\nQuestion 2\n"
            "Historical                    Current                   Expectations\n"
            "Average inflation: 2.3%       Current inflation: 2%      Expected inflation: 1.9%"
        )
        self.assertEqual(find_definition_candidates(exercise, 12), [])

    def test_wrapped_bias_table_definitions_do_not_include_impact_or_mitigation(self):
        def row(bias, meaning, impact, mitigation):
            return f"{bias:28}{meaning:36}{impact:34}{mitigation}"

        page = "\n".join([
            row("Bias", "Definition", "Portfolio Impact", "Mitigation"),
            row("Loss Aversion", "Fear losses more than", "Too conservative", "Counter with"),
            row("", "equivalent gains", "portfolios", "a policy"),
            row("Framing Bias", "React to the way a choice is", "Inconsistent preferences", "Compare measures"),
            row("", "presented", "", ""),
        ])
        candidates = find_definition_candidates(page, 14)
        self.assertEqual([(c["term"], c["definition"]) for c in candidates], [
            ("Loss Aversion", "Fear losses more than equivalent gains"),
            ("Framing Bias", "React to the way a choice is presented"),
        ])


    def test_science_glossary_keeps_each_meaning_separate_from_other_columns(self):
        rows = [
            ("Phenomenon", "Meaning", "Effect", "Example"),
            ("Reflection", "Light returns from a surface.", "A mirror image forms.", "Mirror"),
            ("Refraction", "Light bends at a boundary.", "Objects appear displaced.", "Prism"),
        ]
        page = "\n".join(
            f"{term:<20}{meaning:<38}{effect:<32}{example}"
            for term, meaning, effect, example in rows
        )
        found = find_definition_candidates(page, 3)
        self.assertEqual(
            [(item["term"], item["definition"]) for item in found],
            [(term, meaning) for term, meaning, _, _ in rows[1:]],
        )
        comparisons = find_comparison_candidates(page, 3)
        self.assertEqual(comparisons[0]["columns"], ["Reflection", "Refraction"])
        self.assertEqual([row["name"] for row in comparisons[0]["rows"]], ["Meaning", "Effect", "Example"])


class FormulaDetectionTests(SimpleTestCase):
    def test_short_equations_are_editable(self):
        candidates = find_formula_candidates(
            "DIFFUSION\nJ = -D (dC/dx)\nMEMBRANE\nP = D/L; |J| = P (C1 - C2)", 3
        )
        self.assertEqual(len(candidates), 3)
        self.assertEqual(candidates[0]["title"], "Diffusion (J)")
        self.assertEqual(candidates[0]["page"], 3)
        self.assertEqual(candidates[0]["structure"][0]["value"], "J")
        self.assertEqual(candidates[0]["structure"][0]["type"], "variable")

    def test_prose_and_complex_expressions_are_not_suggested(self):
        self.assertEqual(find_formula_candidates(
            "A solution has C = 5 because this is its starting value.\n"
            "C1 = 2; C2 = 3; therefore the answer is C = 5.\n"
            "a = b = c", 1,
        ), [])
        with self.assertRaises(ValueError):
            equation_to_structure("a = b = c")

    def test_superscript_exponents_become_editable_caret_tokens(self):
        structure = equation_to_structure("F = m*a²")
        self.assertEqual(
            [item["value"] for item in structure],
            ["F", "=", "m", "*", "a", "^", "2"],
        )

    def test_pasted_formula_keeps_supported_tokens_when_a_symbol_is_unknown(self):
        result = pasted_equation_to_structure("F = m*a² + √q")
        self.assertEqual(
            [item["value"] for item in result["structure"]],
            ["F", "=", "m", "*", "a", "^", "2", "+", "q"],
        )
        self.assertTrue(result["partial"])
        self.assertIn("skipped", result["message"])

    def test_comma_linked_function_parameters_stay_one_variable(self):
        structure = equation_to_structure(
            "PVIFA( k, n ) = [ 1 - ( 1 + k )-n ] / k"
        )
        self.assertIn("k,n", [item["value"] for item in structure])
        self.assertEqual(
            [item["type"] for item in structure if item["value"] in {"[", "]"}],
            ["symbol", "symbol"],
        )

    def test_named_quantities_and_worked_examples(self):
        candidates = find_formula_candidates(
            "Nominal Growth = Real Growth + Inflation\n"
            "Step 1: Calculate Total Cost\n"
            "Total Cost = Unit Cost * Quantity = 4 * 7 = 28\n"
            "28 = 4 * Example Quantity\n"
            "Example Quantity = 7",
            12,
        )
        self.assertEqual([item["equation"] for item in candidates], [
            "Nominal Growth = Real Growth + Inflation",
            "Total Cost = Unit Cost * Quantity",
        ])
        self.assertEqual(
            [item["value"] for item in candidates[0]["structure"]],
            ["Nominal Growth", "=", "Real Growth", "+", "Inflation"],
        )

    def test_algebra_still_supports_juxtaposition_and_zero_on_the_left(self):
        candidates = find_formula_candidates("s = v t\n0 = A - B", 4)
        self.assertEqual(len(candidates), 2)
        self.assertEqual(
            [item["value"] for item in candidates[0]["structure"]],
            ["s", "=", "v", "t"],
        )

    def test_stacked_fraction_uses_denominator_and_skips_worked_substitution(self):
        numerator = "     Cap Rate    =  Net Operating Income (NOI)"
        below = "                           Property Value"
        candidates = find_formula_candidates(
            f"Solution\nQuestion 1\n{numerator}\n{below}\nE(R) = 3.8 + 4.8 + 6.1 = 14.7", 6,
        )
        self.assertEqual([item["equation"] for item in candidates], [
            "Cap Rate = (Net Operating Income (NOI)) / (Property Value)",
        ])
        self.assertIn("/", [part["value"] for part in candidates[0]["structure"]])

    def test_worked_mean_keeps_the_division_visible_in_the_general_formula(self):
        text = (
            "Solution\nQuestion 2\nCalculate the Expected Return of the Equal-Weighted Portfolio\n"
            "E(R   ) =  3.8 +  4.8  +  6.1  =  4.9%\n"
            "    p              3"
        )
        candidates = find_formula_candidates(text, 9)
        self.assertEqual([option["equation"] for option in candidates], [
            "Equal-Weighted Portfolio Return = Sum of Asset Returns / Number of Investments",
        ])

    def test_formula_legends_and_example_rates_are_not_equations(self):
        page = (
            "Tax adjustment\n"
            "Coupon = 3%\n"
            "After-tax return\n"
            "𝑟𝑎𝑡 = 𝑟𝑝𝑡 1 − 𝑡\n"
            "Where:\n"
            " • 𝑟𝑎𝑡 = after-tax return\n"
            " • 𝑟𝑝𝑡 = pre-tax return\n"
            " • 𝑡 = tax rate\n"
            "Human capital = Future earnings capacity."
        )
        candidates = find_formula_candidates(page, 9)
        self.assertEqual([(item["title"], item["equation"]) for item in candidates], [
            ("After-tax return", "rat = rpt * (1 - t)"),
        ])


    def test_formula_legend_restores_a_missing_adjustment_group_in_physics(self):
        page = (
            "Signal adjustment\n"
            "s = b 1 − a\n"
            "Where:\n"
            "• s = after-attenuation signal\n"
            "• b = before-attenuation reference signal\n"
            "• a = attenuation rate\n"
            "Control parameter\n"
            "α = 5%"
        )
        found = find_formula_candidates(page, 7)
        self.assertEqual([item["equation"] for item in found], ["s = b * (1 - a)", "α = 5%"])


class StructuredDetectionTests(SimpleTestCase):
    def test_sample_style_list_steps_note_and_comparison(self):
        page = (
            "Assumptions to check\n"
            "Mix each chamber thoroughly.\n"
            "The concentration difference stays steady.\n"
            "Worked method for estimating permeability\n"
            "1     Record the chamber concentrations\n"
            "      Use two samples.\n"
            "2     Calculate permeability\n"
            "      Divide diffusivity by thickness.\n"
            "Two transport mechanisms compared\n"
            "Feature          Passive diffusion          Carrier transport\n"
            "Driving force    Concentration difference          Coupled gradient\n"
            "Saturation       Not expected in this model     Often saturates\n"
            "Study note. Check the units before using the equations.\n"
        )
        lists = find_list_candidates(page, 2)
        steps = find_step_candidates(page, 2)
        notes = find_note_candidates(page, 2)
        comparisons = find_comparison_candidates(page, 2)
        self.assertEqual(len(lists), 1)
        self.assertEqual(len(lists[0]["items"]), 2)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["steps"][1]["text"], "Calculate permeability")
        self.assertEqual(len(notes), 1)
        self.assertEqual(len(comparisons), 1)
        self.assertEqual(comparisons[0]["columns"], ["Passive diffusion", "Carrier transport"])
        self.assertEqual(len(comparisons[0]["rows"]), 2)

    def test_unmarked_prose_is_not_a_structured_suggestion(self):
        prose = "An experiment can include several measurements.\nThese values may be compared later."
        self.assertEqual(find_list_candidates(prose, 1), [])
        self.assertEqual(find_step_candidates(prose, 1), [])
        self.assertEqual(find_note_candidates(prose, 1), [])
        self.assertEqual(find_comparison_candidates(prose, 1), [])

    def test_contents_page_is_not_mistaken_for_steps(self):
        contents = (
            "Contents\nHow to use this guide 2\n"
            "1. Performance evaluation: the big picture 5\n"
            "2. Types of attribution 5\n3. Benchmarks 8"
        )
        self.assertEqual(find_step_candidates(contents, 3), [])

    def test_realistic_lists_and_numbered_process_are_detected(self):
        page = (
            "An effective attribution process must:\n"
            "� reconcile to total active return;\n"
            "� reflect the manager's real decision process;\n"
            "� quantify the manager's active decisions.\n"
            "A defensible evaluation of skill\n"
            "1 Confirm that the benchmark matches the mandate.\n"
            "2 Measure absolute and benchmark-relative return.\n"
            "3 Identify the decisions that generated the return.\n"
            "4 Measure the risk introduced by those decisions."
        )
        lists = find_list_candidates(page, 9)
        steps = find_step_candidates(page, 9)
        self.assertEqual(len(lists), 1)
        self.assertEqual(len(lists[0]["items"]), 3)
        self.assertEqual(steps[0]["title"], "A defensible evaluation of skill")
        self.assertEqual(len(steps[0]["steps"]), 4)

    def test_step_table_uses_section_heading_not_column_headings(self):
        page = (
            "How to calculate a weighted result\n"
            "Step       Action                         Why it matters\n"
            "1          Multiply each value by weight  Creates each weighted contribution.\n"
            "2          Add the contributions           Produces the combined result.\n"
            "3          Check the total weight           Confirms the inputs are complete.\n"
        )
        steps = find_step_candidates(page, 10)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["title"], "How to calculate a weighted result")
        self.assertEqual(steps[0]["steps"][0]["text"], "Multiply each value by weight")
        self.assertEqual(
            steps[0]["steps"][1]["description"],
            "Produces the combined result.",
        )

    def test_callouts_and_formula_guidance_become_notes(self):
        page = (
            "Core relationship\n\n"
            "Measurement is the foundation. Attribution explains the measured result.\n\n"
            "1. Portfolio and benchmark return\n"
            "R = sum(w_i x R_i)\n\n"
            "TL;DR: Calculate the weighted return of the portfolio.\n\n"
            "Interpretation: Add each segment's weighted contribution.\n\n"
            "Exam trap: Portfolio and benchmark weights should sum to 100%."
        )
        notes = find_note_candidates(page, 11)
        self.assertEqual([item["title"] for item in notes], [
            "Core relationship", "Portfolio and benchmark return notes",
        ])
        self.assertIn("Interpretation:", notes[1]["content"])

    def test_aligned_tables_and_paired_versus_text_become_comparisons(self):
        table = (
            "Return attribution versus risk attribution\n"
            "Type                Focus                       Typical question\n"
            "Return attribution  Consequences for return     Did allocation add value?\n"
            "Risk attribution    Consequences for risk       Which decisions created risk?\n"
            "Macro versus micro attribution\n"
            "� Macro attribution: Evaluates the sponsor's allocation decisions.\n"
            "� Micro attribution: Evaluates the manager's security decisions."
        )
        comparisons = find_comparison_candidates(table, 5)
        self.assertEqual(len(comparisons), 2)
        self.assertEqual(comparisons[0]["columns"], ["Focus", "Typical question"])
        self.assertEqual(comparisons[0]["rows"][1]["name"], "Risk attribution")
        self.assertEqual(comparisons[1]["columns"], ["Macro attribution", "Micro attribution"])

    def test_numbered_factors_and_explicit_steps_keep_separate_types(self):
        page = (
            "3. Pressure and Flow\n"
            "Three causes:\n"
            "  1. Heat.\n"
            "  2. Elevation.\n"
            "  3. Pipe diameter.\n"
            "\n"
            "Measure pipe flow\n"
            "Step 1: Record fluid volume\n"
            "    Record volume in litres.\n"
            "Step 2: Calculate the flow rate\n"
            "    Divide by the elapsed time.\n"
            "Exam Tip: Use consistent units for volume and elapsed time."
        )
        steps = find_step_candidates(page, 8)
        lists = find_list_candidates(page, 8)
        notes = find_note_candidates(page, 8)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["title"], "Measure pipe flow")
        self.assertEqual(steps[0]["steps"][1]["description"], "Divide by the elapsed time.")
        self.assertEqual(len(lists), 1)
        self.assertEqual([entry["text"] for entry in lists[0]["items"]], ["Heat.", "Elevation.", "Pipe diameter."])
        self.assertEqual(len(notes), 1)
        self.assertIn("consistent units", notes[0]["content"])

    def test_locally_labelled_strengths_are_compared_across_pages(self):
        pages = (
            "2. Transport Models\n2.1. Passive Model\nStrengths\n"
            "    \u2022 Requires few parameters.\n    \u2022 Is easy to calibrate.\n"
            "Weaknesses\n    \u2022 Is sensitive to temperature.\n    \u2022 Has limited scope.",
            "2. Transport Models\n2.2. Active Model\nUses:\n    \u2022 Direct measures\n    \u2022 Indirect measures\n"
            "Strengths\n    \u2022 Represents more mechanisms.\n    \u2022 Allows changing rates.\n"
            "Weaknesses\n    \u2022 Is costly to calibrate.\n    \u2022 Needs additional sensors.",
        )
        lists = [item for n, page in enumerate(pages, 1) for item in find_list_candidates(page, n)]
        self.assertIn("Active Model \u2014 Strengths", [item["title"] for item in lists])
        result = list(group_comparisons(lists))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["columns"], ["Passive Model", "Active Model"])
        self.assertEqual([row["name"] for row in result[0]["rows"]], ["Strengths", "Weaknesses"])

    def test_wrapped_comparison_header_does_not_repeat_or_mix_columns(self):
        def row(label, left, right):
            return f"{label:20}{left:55}{right}"

        page = "\n".join([
            "Question 4: Diffusion Models",
            row("", "Approach A (with steady", "Approach B (with variable"),
            row("", "conditions)", "conditions)"),
            row("Strengths", "\u2022 Simple to", "\u2022 Handles variation."),
            row("", "implement.", "\u2022 Adapts to new data."),
            row("Weaknesses", "\u2022 Assumes a fixed rate.", "\u2022 Requires more samples."),
        ])
        result = find_comparison_candidates(page, 9)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["columns"], [
            "Approach A (with steady conditions)",
            "Approach B (with variable conditions)",
        ])
        left, right = result[0]["rows"][0]["cells"]
        self.assertEqual(left, "\u2022 Simple to implement.")
        self.assertIn("Adapts to new data", right)

    def test_outcome_table_can_have_vertical_gaps_between_rows(self):
        page = (
            "Question 6: Effects of Temperature\n"
            "Variable                    Effect of warmer solution\n"
            "Reaction speed              Increases\n\n"
            "Dissolved gas               Decreases\n\n"
            "Solution volume             Increases slightly"
        )
        result = find_comparison_candidates(page, 10)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["columns"], ["Reaction speed", "Dissolved gas"])
        self.assertEqual(result[0]["rows"][0]["cells"], ["Increases", "Decreases"])

    def test_decimals_and_equations_do_not_interrupt_worked_steps(self):
        source = (
            "Solution\nQuestion 4\n"
            "Step 1: Calculate the cap rate change\n"
            "Current cap rate = 5.7%\n"
            "Expected cap rate = 5.5%\n"
            "                  5.7%\n"
            "                  14.5\n"
            "Step 2: Calculate the expected return\n"
            "Expected Return = 11.71%\n"
        )
        result = find_step_candidates(source, 20)
        self.assertEqual(len(result), 1)
        self.assertEqual(
            [step["text"] for step in result[0]["steps"]],
            ["Calculate the cap rate change", "Calculate the expected return"],
        )

    def test_comparison_can_read_named_prose_sections(self):
        text = (
            "Export Flows vs Capital Flows\n"
            "Export Flows\n"
            "Usually change gradually over several periods.\n"
            "Capital Flows\n"
            "Usually:\n"
            "    Move more quickly.\n"
            "    React to rate changes."
        )
        items = find_comparison_candidates(text, 11)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["columns"], ["Export Flows", "Capital Flows"])
        self.assertEqual(items[0]["rows"][0]["cells"][0], "Usually change gradually over several periods.")
        self.assertIn("React to rate changes.", items[0]["rows"][0]["cells"][1])

    def test_comparison_keeps_single_letter_option_columns_separate(self):
        def row(label, a, b, c):
            return f"{label:30}{a:15}{b:15}{c}"

        page = "\n".join([
            "Question 1: Which plan fits?",
            row("Asset Class", "A", "B", "C"),
            row("Equities", "60%", "70%", "80%"),
            row("Bonds", "40%", "30%", "20%"),
        ])
        results = find_comparison_candidates(page, 15)
        self.assertEqual([item["columns"] for item in results], [["A", "B"], ["A", "C"], ["B", "C"]])
        self.assertEqual([item["rows"][0]["cells"] for item in results], [
            ["60%", "70%"], ["60%", "80%"], ["70%", "80%"],
        ])

    def test_conditional_allocation_procedure_requires_an_explicit_action(self):
        source = (
            "4. Revising the Strategic Asset Allocation\n"
            "Exam Tip:\n"
            "When reviewing the portfolio, look for material changes in:\n"
            "1. Goals\n2. Constraints\n3. Beliefs\n"
            "If any of these have changed significantly:\n"
            "Conduct a new asset allocation study."
        )
        result = find_step_candidates(source, 19)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(result[0]["steps"]), 4)
        self.assertEqual(result[0]["steps"][-1]["text"], "Conduct a new asset allocation study.")
        self.assertEqual(find_step_candidates(source.replace("Conduct a new asset allocation study.", ""), 19), [])

    def test_worked_tax_example_checks_the_printed_result_before_reusing_it(self):
        page = "After-tax return: 0.03   1 − 0.40   = 1.8%"
        notes = find_note_candidates(page, 6)
        steps = find_step_candidates(page, 6)
        self.assertEqual(len(steps), 1)
        self.assertEqual(len(steps[0]["steps"]), 3)
        self.assertIn("3% becomes 1.8% at a tax rate of 40%", notes[0]["content"])
        wrong = page.replace("1.8%", "8%")
        self.assertEqual(find_note_candidates(wrong, 6), [])
        self.assertEqual(find_step_candidates(wrong, 6), [])


    def test_ordered_laboratory_instructions_can_be_in_one_paragraph(self):
        page = (
            "Calibrate the sensor\n"
            "First, record the reference value. Then, measure the second value. "
            "Finally, compare the two readings."
        )
        found = find_step_candidates(page, 5)
        self.assertEqual(len(found), 1)
        self.assertEqual([step["text"] for step in found[0]["steps"]], [
            "Record the reference value.",
            "Measure the second value.",
            "Compare the two readings.",
        ])

    def test_comparison_uses_named_entities_and_excludes_totals(self):
        page = (
            "Materials in the test specimen\n"
            "Material                    Mass Share\n"
            "Aluminium                   60%\n"
            "Copper                      40%\n"
            "Total                       100%"
        )
        found = find_comparison_candidates(page, 6)
        self.assertEqual([item["columns"] for item in found], [["Aluminium", "Copper"]])
        self.assertEqual(found[0]["rows"], [{"name": "Mass Share", "cells": ["60%", "40%"]}])

        page = (
            "Material         Density          Melting Point\n"
            "Aluminium        2.7 g/cm³         660 °C\n"
            "Copper           8.9 g/cm³         1085 °C"
        )
        found = find_comparison_candidates(page, 7)
        self.assertEqual([item["columns"] for item in found], [["Aluminium", "Copper"]])
        self.assertEqual([row["name"] for row in found[0]["rows"]], ["Density", "Melting Point"])


    def test_spaced_revision_tables_keep_names_and_wrapped_rows(self):
        page = (
            "Market classification\n"
            "Classify by       One market                         Other market\n\n"
            "Term              Money market: short-term loans     Capital market: long-term funding\n"
            "                  that mature quickly.               through shares and bonds.\n\n"
            "Who receives      Primary: the issuer receives       Secondary: the seller receives\n"
            "cash              the proceeds.                     the proceeds.\n\n"
            "SPAC: a listed acquisition company. Seasoned offering: further equity from a listed company."
        )
        cards = find_definition_candidates(page, 1)
        self.assertCountEqual([card["term"] for card in cards], [
            "Money market", "Capital market", "Primary", "Secondary", "SPAC", "Seasoned offering",
        ])
        self.assertIn("through shares and bonds.", cards[1]["definition"])
        pairs = find_comparison_candidates(page, 1)
        self.assertEqual([pair["columns"] for pair in pairs], [
            ["Money market", "Capital market"], ["Primary", "Secondary"],
        ])
        self.assertEqual(pairs[1]["rows"][0]["name"], "Who receives cash")

    def test_numbered_quiz_calculations_use_their_headings_and_keep_results(self):
        page = (
            "Pricing methods\n"
            "From cost to final price\n\n"
            " 1. Q4 · Cost. 20 × 5 = 100.\n"
            " 2. Q4 · Markup. 100 × 0.20 = 20.\n"
            " 3. Q5 · Materials. 10 × 4 = 40.\n"
            " 4. Q5 · Total. 40 + 30 = 70.\n\n"
            "Amount                   Year 1\n"
            "Costs                    50"
        )
        steps = find_step_candidates(page, 2)
        self.assertEqual([card["title"] for card in steps], [
            "From cost to final price (Q4)", "From cost to final price (Q5)",
        ])
        self.assertEqual(steps[1]["steps"][-1], {"text": "Total", "description": "40 + 30 = 70."})
        self.assertEqual(find_list_candidates(page, 2), [])

    def test_formula_continuations_keep_the_full_denominator_and_brackets(self):
        page = (
            "  Adjusted price = (Total value of old stock + Total value of new stock) / Total shares\n"
            "  after issue\n\n"
            "  Value per unit = (Market price - Subscription price) / (1 + New shares\n"
            "  / Old shares)\n"
        )
        formulas = find_formula_candidates(page, 3)
        self.assertEqual([card["equation"] for card in formulas], [
            "Adjusted price = (Total value of old stock + Total value of new stock) / Total shares after issue",
            "Value per unit = (Market price - Subscription price) / (1 + New shares / Old shares)",
        ])


class PdfImageOcrLimitTests(SimpleTestCase):
    class ImageCollection:
        def __init__(self, images):
            self._images = images

        def keys(self):
            return list(range(len(self._images)))

        def __getitem__(self, key):
            return type("PdfImage", (), {"image": self._images[key]})()

    @patch("dashboard.pdf_image_ocr._run_ocr", return_value="Readable image text")
    def test_unlimited_budget_checks_every_eligible_image_on_one_page(self, ocr):
        page = type("PdfPage", (), {
            "images": self.ImageCollection([
                Image.new("RGB", (300, 300), "white") for _ in range(5)
            ])
        })()
        unlimited = scan_page_images(page, None)
        bounded = scan_page_images(page, 8)
        self.assertEqual(unlimited["checked"], 5)
        self.assertFalse(unlimited["limit_reached"])
        self.assertEqual(bounded["checked"], 2)
        self.assertTrue(bounded["limit_reached"])
        self.assertEqual(ocr.call_count, 7)


class DefinitionPdfLabTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.admin = users.objects.create_superuser(
            username="pdf_admin", email="admin@example.com", password="Safe-test-password-123!"
        )
        self.student = users.objects.create_user(
            username="pdf_student", password="Safe-test-password-123!"
        )
        self.subject = Subject.objects.create(user=self.admin, name="Biology")
        self.student_subject = Subject.objects.create(user=self.student, name="Maths")
        self.url = reverse("definition_pdf_lab", args=[self.subject.pk])
        self.client.force_login(self.admin)
        session = self.client.session
        session["onboarding_profile"] = {"name": "Admin"}
        session["onboarding_subjects"] = [
            {"name": self.subject.name, "database_id": self.subject.pk}
        ]
        session.save()

    @staticmethod
    def pdf_upload(lines_by_page):
        buffer = BytesIO()
        document = canvas.Canvas(buffer, pageCompression=0)
        for lines in lines_by_page:
            for index, line in enumerate(lines):
                document.drawString(50, 780 - index * 22, line)
            document.showPage()
        document.save()
        return SimpleUploadedFile(
            "biology-chapter.pdf", buffer.getvalue(), content_type="application/pdf"
        )

    def scan_definitions(self, lines=None):
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([lines or [
                "Definition 1 Photosynthesis: The process by which plants use light to make food.",
                "Definition 2 Osmosis: The movement of water through a selectively permeable membrane.",
            ]]),
            "start_page": "1",
            "pages_to_scan": "1",
        })
        self.assertEqual(response.status_code, 200)
        return self.client.session[SESSION_KEY]["id"]

    def scan_formulas(self, book_name="", chapter=""):
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([[
                "DIFFUSION", "J = -D (dC/dx)",
                "MEMBRANE", "P = D/L", "|J| = P (C1 - C2)",
            ]]),
            "start_page": "1", "pages_to_scan": "1",
            "book_name": book_name, "chapter": chapter,
        })
        self.assertEqual(response.status_code, 200)
        return response, self.client.session[SESSION_KEY]["id"]

    def test_step_sequence_continues_across_pdf_pages(self):
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([
                [
                    "A defensible evaluation of skill",
                    "1 Confirm the benchmark matches the mandate.",
                    "2 Measure absolute and relative return.",
                    "3 Identify the decisions that generated the return.",
                ],
                [
                    "4 Measure the risk introduced by the decisions.",
                    "5 Evaluate risk-adjusted results.",
                ],
            ]),
            "start_page": "1", "pages_to_scan": "2",
        })
        self.assertEqual(response.status_code, 200)
        scan = self.client.session[SESSION_KEY]["scan"]
        self.assertEqual(len(scan["step_candidates"]), 1)
        self.assertEqual(
            [item["text"] for item in scan["step_candidates"][0]["steps"]],
            [
                "Confirm the benchmark matches the mandate.",
                "Measure absolute and relative return.",
                "Identify the decisions that generated the return.",
                "Measure the risk introduced by the decisions.",
                "Evaluate risk-adjusted results.",
            ],
        )

    @staticmethod
    def structured_pdf_upload():
        buffer = BytesIO()
        document = canvas.Canvas(buffer, pageCompression=0)
        y = 780

        def line(text, x=50, gap=22):
            nonlocal y
            document.drawString(x, y, text)
            y -= gap

        line("Assumptions to check")
        line("Mix each chamber thoroughly so the sample represents the whole chamber.")
        line("The concentration difference remains steady during measurement.")
        line("Worked method for estimating permeability")
        line("1     Record the chamber concentrations")
        line("Use two samples from the chambers.", x=70)
        line("2     Calculate permeability")
        line("Divide diffusivity by thickness.", x=70)
        line("Two transport mechanisms compared")
        document.drawString(50, y, "Feature")
        document.drawString(220, y, "Passive diffusion")
        document.drawString(410, y, "Carrier transport")
        y -= 22
        document.drawString(50, y, "Driving force")
        document.drawString(220, y, "Concentration difference")
        document.drawString(410, y, "Coupled gradient")
        y -= 22
        document.drawString(50, y, "Saturation")
        document.drawString(220, y, "Not expected")
        document.drawString(410, y, "Often saturates")
        y -= 22
        line("Study note. Check the units and assumptions before using these equations.")
        document.showPage()
        document.save()
        return SimpleUploadedFile("structured.pdf", buffer.getvalue(), content_type="application/pdf")

    @staticmethod
    def image_pdf_upload(with_text=False, small=False, pages=1):
        buffer = BytesIO()
        document = canvas.Canvas(buffer, pageCompression=0)
        image = Image.new("RGB", (30, 30) if small else (900, 400), "white")
        ImageDraw.Draw(image).text((20, 80) if not small else (2, 2), "Osmosis definition", fill="black")
        for _ in range(pages):
            document.drawImage(ImageReader(image), 50, 340, width=450, height=200)
            if with_text:
                document.drawString(50, 780, "Definition 1 Force: A push or pull that changes motion.")
            document.showPage()
        document.save()
        return SimpleUploadedFile("image-page.pdf", buffer.getvalue(), content_type="application/pdf")

    def scan_structured(self, book_name="", chapter=""):
        response = self.client.post(self.url, {
            "pdf_file": self.structured_pdf_upload(),
            "start_page": "1", "pages_to_scan": "1",
            "book_name": book_name, "chapter": chapter,
        })
        self.assertEqual(response.status_code, 200)
        return response, self.client.session[SESSION_KEY]["id"]

    def test_superuser_can_preview_candidates_with_correct_pdf_pages(self):
        upload = self.pdf_upload([
            ["Definitions", "Photosynthesis: The process by which plants use light to make food."],
            ["Definition 2.1 Osmosis: The movement of water", "across a permeable membrane."],
        ])
        response = self.client.post(self.url, {
            "pdf_file": upload, "start_page": "1", "pages_to_scan": "2",
        })
        self.assertEqual(response.status_code, 200)
        scan = response.context["scan"]
        self.assertEqual(scan["total_pages"], 2)
        self.assertEqual(scan["text_pages"], 2)
        self.assertEqual(
            [(item["term"], item["page"]) for item in scan["candidates"]],
            [("Photosynthesis", 1), ("Osmosis", 2)],
        )
        self.assertContains(response, "Photosynthesis")
        self.assertEqual(KnowledgeUnit.objects.count(), 0)
        self.assertEqual(Definition.objects.count(), 0)

    def test_worked_answer_with_conflicting_inputs_is_excluded(self):
        upload = self.pdf_upload([
            [
                "Activity 02", "Question 4",
                "Expected cap rate at the end of the period                12.0%",
            ],
            [
                "Solution", "Question 4",
                "Step 1: Calculate the cap rate change",
                "Expected cap rate = 5.5%",
                "Step 2: Calculate the expected return",
                "Expected return = 11.71%",
                "Therefore, the expected return is approximately 11.71%.",
            ],
        ])
        response = self.client.post(self.url, {
            "pdf_file": upload, "start_page": 1, "pages_to_scan": 2,
        })
        self.assertContains(response, "The worked answer was skipped.")
        scan = response.context["scan"]
        self.assertEqual(len(scan["input_mismatches"]), 1)
        self.assertEqual(scan["input_mismatches"][0]["prompt_value"], "12.0%")
        self.assertEqual(scan["input_mismatches"][0]["solution_value"], "5.5%")
        self.assertEqual(scan["note_candidates"], [])
        self.assertEqual(len(scan["step_candidates"]), 1)
        self.assertTrue(all(not step["description"] for step in scan["step_candidates"][0]["steps"]))

    def test_can_scan_later_page_range(self):
        upload = self.pdf_upload([
            ["Force: A push or pull that changes how an object moves."],
            ["Mass: The amount of matter contained within an object."],
        ])
        response = self.client.post(self.url, {
            "pdf_file": upload, "start_page": "2", "pages_to_scan": "1",
        })
        self.assertEqual(
            [item["term"] for item in response.context["scan"]["candidates"]],
            ["Mass"],
        )

    def test_scanned_pdf_without_text_explains_ocr_limit(self):
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([[]]),
            "start_page": "1", "pages_to_scan": "1",
        })
        self.assertEqual(response.context["scan"]["text_pages"], 0)
        self.assertContains(response, "No readable text was found")

    def test_image_ocr_runs_only_for_embedded_images_and_marks_suggestions(self):
        with patch("dashboard.pdf_image_ocr._run_ocr") as ocr:
            self.scan_definitions()
            ocr.assert_not_called()
            ocr.return_value = (
                "Definition 1 Osmosis: The movement of water through a selectively permeable membrane."
            )
            response = self.client.post(self.url, {
                "pdf_file": self.image_pdf_upload(with_text=True),
                "start_page": "1", "pages_to_scan": "1",
            })
        self.assertEqual(ocr.call_count, 1)
        scan = response.context["scan"]
        self.assertEqual(scan["image_pages"], 1)
        self.assertEqual(scan["images_checked"], 1)
        self.assertEqual(scan["image_text_pages"], 1)
        self.assertEqual({item["term"] for item in scan["candidates"]}, {"Force", "Osmosis"})
        image_item = next(item for item in scan["candidates"] if item["term"] == "Osmosis")
        self.assertEqual(image_item["source"], "image")
        self.assertEqual(image_item["confidence"], "possible")
        self.assertContains(response, "From image · check carefully")

    def test_small_decoration_does_not_start_ocr(self):
        with patch("dashboard.pdf_image_ocr._run_ocr") as ocr:
            response = self.client.post(self.url, {
                "pdf_file": self.image_pdf_upload(small=True),
                "start_page": "1", "pages_to_scan": "1",
            })
        ocr.assert_not_called()
        self.assertEqual(response.context["scan"]["image_pages"], 1)
        self.assertEqual(response.context["scan"]["images_checked"], 0)

    def test_image_only_page_can_suggest_other_learning_types(self):
        ocr_text = (
            "DIFFUSION\nJ = -D (dC/dx)\n"
            "Study note. Always check the units before applying this equation."
        )
        with patch("dashboard.pdf_image_ocr._run_ocr", return_value=ocr_text):
            response = self.client.post(self.url, {
                "pdf_file": self.image_pdf_upload(),
                "start_page": "1", "pages_to_scan": "1",
            })
        scan = response.context["scan"]
        self.assertEqual(scan["text_pages"], 0)
        self.assertEqual(scan["image_text_pages"], 1)
        self.assertEqual(scan["formula_candidates"][0]["source"], "image")
        self.assertEqual(scan["note_candidates"][0]["source"], "image")
        self.assertNotContains(response, "No readable text was found")

    def test_missing_ocr_binary_is_reported_without_failing_text_scan(self):
        with patch("dashboard.pdf_image_ocr._run_ocr", side_effect=FileNotFoundError):
            response = self.client.post(self.url, {
                "pdf_file": self.image_pdf_upload(with_text=True),
                "start_page": "1", "pages_to_scan": "1",
            })
        self.assertContains(response, "recognition is unavailable")
        self.assertEqual(response.context["scan"]["candidates"][0]["term"], "Force")
        self.assertEqual(response.context["scan"]["images_checked"], 0)

    def test_superuser_image_ocr_has_no_count_limit(self):
        with patch("dashboard.pdf_image_ocr._run_ocr", return_value="") as ocr:
            response = self.client.post(self.url, {
                "pdf_file": self.image_pdf_upload(pages=9),
                "start_page": "1", "pages_to_scan": "9",
            })
        self.assertEqual(ocr.call_count, 9)
        self.assertEqual(response.context["scan"]["images_checked"], 9)
        self.assertFalse(response.context["scan"]["image_limit_reached"])

    def test_non_superuser_image_ocr_keeps_bounded_scan_budget(self):
        self.student.beta_lifetime_access = True
        self.student.save(update_fields=["beta_lifetime_access"])
        self.client.force_login(self.student)
        with patch("dashboard.pdf_image_ocr._run_ocr", return_value="") as ocr:
            response = self.client.post(
                reverse("definition_pdf_lab", args=[self.student_subject.pk]),
                {
                    "pdf_file": self.image_pdf_upload(pages=9),
                    "start_page": "1",
                    "pages_to_scan": "9",
                },
            )
        self.assertEqual(ocr.call_count, 8)
        self.assertEqual(response.context["scan"]["images_checked"], 8)
        self.assertTrue(response.context["scan"]["image_limit_reached"])

    def test_superuser_can_scan_more_than_fifty_pages(self):
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([
                [f"Page {page} study material"] for page in range(1, 52)
            ]),
            "start_page": "1",
            "pages_to_scan": "51",
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "scan 1-50 pages")
        self.assertEqual(response.context["scan"]["pages_scanned"], 51)
        self.assertIsNone(response.context["pdf_usage"]["pages_remaining"])

    def test_invalid_file_and_range_show_errors(self):
        invalid = SimpleUploadedFile("notes.txt", b"not a pdf", content_type="text/plain")
        response = self.client.post(self.url, {
            "pdf_file": invalid, "start_page": "1", "pages_to_scan": "1",
        })
        self.assertContains(response, "Choose a .pdf file")
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([["hello"]]),
            "start_page": "1", "pages_to_scan": "0",
        })
        self.assertContains(response, "page count of at least 1")
        self.student.beta_lifetime_access = True
        self.student.save(update_fields=["beta_lifetime_access"])
        self.client.force_login(self.student)
        response = self.client.post(
            reverse("definition_pdf_lab", args=[self.student_subject.pk]),
            {
                "pdf_file": self.pdf_upload([["hello"]]),
                "start_page": "1",
                "pages_to_scan": "51",
            },
        )
        self.assertContains(response, "scan 1-50 pages")
        self.client.force_login(self.admin)
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([["hello"]]),
            "start_page": "2", "pages_to_scan": "1",
        })
        self.assertContains(response, "Start page must be between 1 and 1")

    def test_password_protected_pdf_is_rejected(self):
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.encrypt("secret")
        buffer = BytesIO()
        writer.write(buffer)
        response = self.client.post(self.url, {
            "pdf_file": SimpleUploadedFile("protected.pdf", buffer.getvalue()),
            "start_page": "1", "pages_to_scan": "1",
        })
        self.assertContains(response, "Password-protected PDFs are not supported")

    def test_free_student_cannot_open_lab_or_see_pdf_actions(self):
        self.client.force_login(self.student)
        session = self.client.session
        session["onboarding_profile"] = {"name": "Student"}
        session["onboarding_subjects"] = [
            {"name": self.student_subject.name, "database_id": self.student_subject.pk}
        ]
        session.save()
        student_url = reverse("definition_pdf_lab", args=[self.student_subject.pk])
        self.assertRedirects(self.client.get(student_url), reverse("pricing"))
        self.assertRedirects(self.client.post(student_url), reverse("pricing"))
        page = self.client.get(reverse("subject_detail", args=[0]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Auto Summarize PDF")
        self.assertNotContains(page, 'id="download-summary-button"')

    def test_superuser_cannot_scan_another_users_subject(self):
        response = self.client.get(reverse("definition_pdf_lab", args=[self.student_subject.pk]))
        self.assertEqual(response.status_code, 404)

    def test_anonymous_visitor_is_redirected(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_superuser_sees_button_on_subject_page(self):
        page = self.client.get(reverse("subject_detail", args=[0]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Auto Summarize PDF")
        self.assertContains(page, self.url)

    def test_unfinished_textbook_stays_visible_when_no_pages_are_scheduled_today(self):
        SubjectTextbook.objects.create(
            subject=self.subject,
            name="Science Reader",
            page_count=200,
            pages_summarized=25,
        )
        page = self.client.get(reverse("subject_detail", args=[0]))
        self.assertContains(page, "Textbook Study")
        self.assertContains(page, "Science Reader")
        self.assertContains(page, "175 pages remaining")
        self.assertNotContains(page, "Reset Today&#x27;s Reviews")

    def test_add_one_creates_reviewable_definition_and_cannot_duplicate(self):
        scan_id = self.scan_definitions()
        data = {"action": "add_one", "scan_id": scan_id, "candidate_index": "0"}
        response = self.client.post(self.url, data)
        self.assertRedirects(response, self.url)
        definition = Definition.objects.get(term="Photosynthesis")
        self.assertEqual(definition.knowledge_unit.subject, self.subject)
        self.assertEqual(definition.knowledge_unit.knowledge_type, KnowledgeUnit.KnowledgeType.DEFINITION)
        self.assertTrue(definition.knowledge_unit.active)
        page = self.client.get(self.url)
        self.assertNotContains(page, "Added to review")
        self.assertNotContains(page, "Edit saved definition")
        self.assertEqual(
            [item["term"] for item in page.context["scan"]["candidates"]],
            ["Osmosis"],
        )
        self.client.post(self.url, data)
        self.assertEqual(Definition.objects.count(), 1)

    def test_deleted_suggestion_disappears_and_batch_add_cannot_import_it(self):
        scan_id = self.scan_definitions()
        response = self.client.post(self.url, {
            "action": "dismiss_candidate",
            "kind": "definition",
            "scan_id": scan_id,
            "candidate_index": "0",
        })
        self.assertRedirects(response, self.url)
        page = self.client.get(self.url)
        self.assertEqual(
            [item["term"] for item in page.context["scan"]["candidates"]],
            ["Osmosis"],
        )
        self.assertContains(page, "Delete suggestion")

        self.client.post(self.url, {"action": "add_all", "scan_id": scan_id})
        self.assertEqual(list(Definition.objects.values_list("term", flat=True)), ["Osmosis"])

    def test_structured_suggestion_can_be_deleted_without_creating_an_item(self):
        _, scan_id = self.scan_structured()
        response = self.client.post(self.url, {
            "action": "dismiss_candidate",
            "kind": "steps",
            "scan_id": scan_id,
            "candidate_index": "0",
        })
        self.assertRedirects(response, self.url)
        page = self.client.get(self.url)
        self.assertEqual(page.context["scan"]["step_candidates"], [])
        self.client.post(self.url, {
            "action": "add_steps_all",
            "scan_id": scan_id,
        })
        self.assertEqual(StepList.objects.count(), 0)

    def test_add_all_skips_previously_added_and_exact_existing_definitions(self):
        scan_id = self.scan_definitions()
        self.client.post(self.url, {
            "action": "add_one", "scan_id": scan_id, "candidate_index": "0",
        })
        response = self.client.post(self.url, {"action": "add_all", "scan_id": scan_id})
        self.assertRedirects(response, self.url)
        self.assertEqual(Definition.objects.count(), 2)
        self.assertEqual(KnowledgeUnit.objects.filter(subject=self.subject).count(), 2)
        self.client.post(self.url, {"action": "add_all", "scan_id": scan_id})
        self.assertEqual(Definition.objects.count(), 2)

        new_scan_id = self.scan_definitions()
        self.client.post(self.url, {"action": "add_all", "scan_id": new_scan_id})
        self.assertEqual(Definition.objects.count(), 2)

    def test_edit_before_adding_prefills_existing_editor_then_saves_correction(self):
        scan_id = self.scan_definitions()
        editor_url = reverse("create_definition", args=[self.subject.pk])
        response = self.client.get(editor_url, {
            "subject_index": "0", "pdf_scan_id": scan_id, "pdf_candidate_index": "0",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Photosynthesis")
        self.assertContains(response, "Review detected definition")
        self.assertEqual(Definition.objects.count(), 0)

        response = self.client.post(editor_url, {
            "subject_index": "0",
            "pdf_scan_id": scan_id,
            "pdf_candidate_index": "0",
            "term": "Photosynthesis",
            "definition": "A corrected description of energy conversion in plants.",
        })
        self.assertRedirects(response, self.url)
        definition = Definition.objects.get(term="Photosynthesis")
        self.assertEqual(definition.definition, "A corrected description of energy conversion in plants.")
        self.assertEqual(self.client.session[SESSION_KEY]["saved"]["0"], definition.pk)

        new_scan_id = self.scan_definitions()
        self.client.post(self.url, {"action": "add_all", "scan_id": new_scan_id})
        self.assertEqual(Definition.objects.filter(term="Photosynthesis").count(), 1)
        definition.refresh_from_db()
        self.assertEqual(definition.definition, "A corrected description of energy conversion in plants.")

    def test_stale_scan_or_invalid_candidate_cannot_be_imported(self):
        scan_id = self.scan_definitions()
        for data in (
            {"action": "add_all", "scan_id": "wrong"},
            {"action": "add_all"},
            {"action": "add_one", "scan_id": scan_id, "candidate_index": "999"},
            {"action": "add_one", "scan_id": scan_id, "candidate_index": "bad"},
        ):
            response = self.client.post(self.url, data)
            self.assertEqual(response.status_code, 200)
            self.assertIsNotNone(response.context["error"])
        self.assertEqual(Definition.objects.count(), 0)

    def test_batch_import_is_atomic_when_a_candidate_is_invalid(self):
        scan_id = self.scan_definitions()
        session = self.client.session
        state = session[SESSION_KEY]
        state["scan"]["candidates"][1]["definition"] = ""
        session[SESSION_KEY] = state
        session.save()

        response = self.client.post(self.url, {"action": "add_all", "scan_id": scan_id})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "incomplete")
        self.assertEqual(Definition.objects.count(), 0)
        self.assertEqual(KnowledgeUnit.objects.count(), 0)

    def test_other_users_subject_cannot_receive_imports(self):
        scan_id = self.scan_definitions()
        other_url = reverse("definition_pdf_lab", args=[self.student_subject.pk])
        response = self.client.post(other_url, {"action": "add_all", "scan_id": scan_id})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Definition.objects.count(), 0)

    def test_optional_book_and_chapter_are_applied_to_definitions(self):
        SubjectTextbook.objects.create(subject=self.subject, name="Science Reader", page_count=200)
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([[
                "Diffusion: The movement of particles from high to low concentration."
            ]]),
            "start_page": "1", "pages_to_scan": "1",
            "book_name": "Science Reader", "chapter": "Chapter 2",
        })
        self.assertContains(response, "Science Reader")
        scan_id = self.client.session[SESSION_KEY]["id"]
        editor = self.client.get(reverse("create_definition", args=[self.subject.pk]), {
            "pdf_scan_id": scan_id, "pdf_candidate_index": "0", "subject_index": "0",
        })
        self.assertEqual(editor.context["selected_book"], "Science Reader")
        self.assertEqual(editor.context["chapter"], "Chapter 2")
        self.client.post(self.url, {"action": "add_one", "scan_id": scan_id, "candidate_index": "0"})
        definition = Definition.objects.get(term="Diffusion")
        self.assertEqual((definition.book_name, definition.chapter), ("Science Reader", "Chapter 2"))

    def test_scan_rejects_book_from_another_subject(self):
        SubjectTextbook.objects.create(subject=self.student_subject, name="Private Book", page_count=100)
        response = self.client.post(self.url, {
            "pdf_file": self.pdf_upload([["J = D/L"]]),
            "start_page": "1", "pages_to_scan": "1", "book_name": "Private Book",
        })
        self.assertContains(response, "does not belong to this subject")
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_formula_preview_and_individual_batch_import(self):
        response, scan_id = self.scan_formulas()
        self.assertEqual(len(response.context["scan"]["formula_candidates"]), 3)
        self.assertContains(response, "Add all formulas")
        self.client.post(self.url, {
            "action": "add_formula_one", "scan_id": scan_id, "candidate_index": "0",
        })
        formula = Formula.objects.get(knowledge_unit__title="Diffusion (J)")
        self.assertEqual(formula.knowledge_unit.subject, self.subject)
        self.assertEqual(json.loads(formula.structure)[0]["value"], "J")
        self.assertTrue(FormulaVariable.objects.filter(formula=formula, symbol="J").exists())
        page = self.client.get(self.url)
        self.assertNotContains(page, "Added to review")
        self.assertEqual(len(page.context["scan"]["formula_candidates"]), 2)
        self.client.post(self.url, {"action": "add_formula_all", "scan_id": scan_id})
        self.assertEqual(Formula.objects.count(), 3)
        self.client.post(self.url, {"action": "add_formula_all", "scan_id": scan_id})
        self.assertEqual(Formula.objects.count(), 3)
        _, new_scan_id = self.scan_formulas()
        self.client.post(self.url, {"action": "add_formula_all", "scan_id": new_scan_id})
        self.assertEqual(Formula.objects.count(), 3)

    def test_formula_editor_prefills_context_and_returns_to_scan(self):
        SubjectTextbook.objects.create(subject=self.subject, name="Science Reader", page_count=200)
        _, scan_id = self.scan_formulas("Science Reader", "Chapter 2")
        editor_url = reverse("create_formula", args=[self.subject.pk])
        response = self.client.get(editor_url, {
            "pdf_scan_id": scan_id, "pdf_formula_index": "0", "subject_index": "0",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Review detected formula")
        self.assertEqual(response.context["selected_book"], "Science Reader")
        self.assertEqual(response.context["chapter"], "Chapter 2")
        self.assertEqual(json.loads(response.context["formula_structure"])[0]["value"], "J")
        response = self.client.post(editor_url, {
            "subject_index": "0", "pdf_scan_id": scan_id, "pdf_formula_index": "0",
            "title": "Corrected diffusion law", "formula_structure": response.context["formula_structure"],
            "book_name": "Science Reader", "chapter": "Chapter 2",
        })
        self.assertRedirects(response, self.url)
        formula = Formula.objects.get(knowledge_unit__title="Corrected diffusion law")
        self.assertEqual((formula.book_name, formula.chapter), ("Science Reader", "Chapter 2"))
        self.assertEqual(self.client.session[SESSION_KEY]["saved_formulas"]["0"], formula.pk)

    def test_formula_batch_inherits_selected_book_and_chapter(self):
        SubjectTextbook.objects.create(subject=self.subject, name="Science Reader", page_count=200)
        _, scan_id = self.scan_formulas("Science Reader", "Chapter 2")
        self.client.post(self.url, {"action": "add_formula_all", "scan_id": scan_id})
        self.assertEqual(Formula.objects.count(), 3)
        self.assertEqual(
            Formula.objects.filter(book_name="Science Reader", chapter="Chapter 2").count(),
            3,
        )

    def test_formula_batch_is_atomic_and_rejects_stale_scan(self):
        _, scan_id = self.scan_formulas()
        response = self.client.post(self.url, {"action": "add_formula_all", "scan_id": "stale"})
        self.assertContains(response, "no longer available")
        session = self.client.session
        state = session[SESSION_KEY]
        state["scan"]["formula_candidates"][1]["equation"] = "a = b = c"
        session[SESSION_KEY] = state
        session.save()
        response = self.client.post(self.url, {"action": "add_formula_all", "scan_id": scan_id})
        self.assertContains(response, "manual entry")
        self.assertEqual(Formula.objects.count(), 0)

    def test_structured_preview_uses_collapsed_count_cards(self):
        response, _ = self.scan_structured()
        scan = response.context["scan"]
        for key in ("list_candidates", "step_candidates", "note_candidates", "comparison_candidates"):
            self.assertEqual(len(scan[key]), 1, key)
        self.assertContains(response, 'class="result-group kind-list"')
        self.assertContains(response, 'class="result-group kind-comparison"')
        self.assertContains(response, "1 detected")
        self.assertContains(response, "scan any number of pages and embedded images")
        self.assertContains(response, "Auto Summarize")
        self.assertContains(response, "Summarize a PDF")
        self.assertNotContains(response, "Private prototype")
        self.assertNotContains(response, "For a long textbook, scan one chapter at a time")

    def test_structured_items_can_be_added_individually_and_in_batches(self):
        SubjectTextbook.objects.create(subject=self.subject, name="Science Reader", page_count=200)
        _, scan_id = self.scan_structured("Science Reader", "Chapter 4")
        self.assertRedirects(self.client.post(self.url, {
            "action": "add_list_one", "scan_id": scan_id, "candidate_index": "0",
        }), self.url)
        for kind in ("list", "steps", "note", "comparison"):
            self.assertRedirects(self.client.post(self.url, {
                "action": f"add_{kind}_all", "scan_id": scan_id,
            }), self.url)
        self.assertEqual(BulletList.objects.count(), 1)
        self.assertEqual(BulletList.objects.get().items.count(), 2)
        self.assertEqual(StepList.objects.count(), 1)
        step_list = StepList.objects.get()
        self.assertEqual(step_list.steps.count(), 2)
        self.assertEqual(step_list.knowledge_unit.estimated_minutes, 2)
        self.assertEqual(
            list(step_list.steps.values_list("order", "text", "description")),
            [
                (1, "Record the chamber concentrations", "Use two samples from the chambers."),
                (2, "Calculate permeability", "Divide diffusivity by thickness."),
            ],
        )
        self.assertEqual(Note.objects.count(), 1)
        self.assertEqual(Comparison.objects.count(), 1)
        comparison = Comparison.objects.get()
        self.assertEqual(comparison.columns.count(), 2)
        self.assertEqual(comparison.rows.count(), 2)
        columns = list(comparison.columns.order_by("order", "id"))
        self.assertEqual([column.name for column in columns], [
            "Passive diffusion", "Carrier transport",
        ])
        self.assertEqual([
            (
                row.order,
                row.name,
                [
                    row.cells.get(column=column).content
                    for column in columns
                ],
            )
            for row in comparison.rows.order_by("order", "id")
        ], [
            (1, "Driving force", ["Concentration difference", "Coupled gradient"]),
            (2, "Saturation", ["Not expected", "Often saturates"]),
        ])
        self.assertEqual(self.client.get(reverse("edit_steps", args=[step_list.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("edit_comparison", args=[comparison.pk])).status_code, 200)
        self.assertContains(
            self.client.get(
                reverse("step_review_list", args=[0]),
                {"review_origin": "subject"},
            ),
            step_list.question,
        )
        self.assertContains(
            self.client.get(
                reverse("comparison_review_list", args=[0]),
                {"review_origin": "subject"},
            ),
            comparison.name,
        )
        for model in (BulletList, StepList, Note, Comparison):
            self.assertEqual(model.objects.get().book_name, "Science Reader")
            self.assertEqual(model.objects.get().chapter, "Chapter 4")
        saved_page = self.client.get(self.url)
        for key in (
            "list_candidates", "step_candidates",
            "note_candidates", "comparison_candidates",
        ):
            self.assertEqual(saved_page.context["scan"][key], [])
        _, new_scan_id = self.scan_structured("Science Reader", "Chapter 4")
        for kind in ("list", "steps", "note", "comparison"):
            self.client.post(self.url, {"action": f"add_{kind}_all", "scan_id": new_scan_id})
        self.assertEqual((BulletList.objects.count(), StepList.objects.count(), Note.objects.count(), Comparison.objects.count()), (1, 1, 1, 1))

    def test_auto_summarized_items_appear_in_subject_review_library_even_off_schedule(self):
        StudyAvailability.objects.create(user=self.admin)

        definition_scan_id = self.scan_definitions()
        self.client.post(self.url, {
            "action": "add_all",
            "scan_id": definition_scan_id,
        })

        _, formula_scan_id = self.scan_formulas()
        self.client.post(self.url, {
            "action": "add_formula_all",
            "scan_id": formula_scan_id,
        })

        _, structured_scan_id = self.scan_structured()
        for kind in ("list", "steps", "note", "comparison"):
            self.client.post(self.url, {
                "action": f"add_{kind}_all",
                "scan_id": structured_scan_id,
            })

        detail = self.client.get(reverse("subject_detail", args=[0]))
        self.assertEqual(detail.context["due_definition_count"], 2)
        self.assertGreaterEqual(detail.context["due_formula_count"], 1)
        self.assertEqual(detail.context["due_bullet_list_count"], 1)
        self.assertEqual(detail.context["due_step_list_count"], 1)
        self.assertEqual(detail.context["due_comparison_count"], 1)
        self.assertEqual(detail.context["note_count"], 1)

        review_pages = (
            ("definition_review_list", "Photosynthesis"),
            ("formula_review_list", "Diffusion"),
            ("list_review_list", "Assumptions to check"),
            ("step_review_list", "Worked method for estimating permeability"),
            ("comparison_review_list", "Two transport mechanisms compared"),
        )
        for route_name, expected_text in review_pages:
            response = self.client.get(
                reverse(route_name, args=[0]),
                {"review_origin": "subject"},
            )
            self.assertContains(response, expected_text)
            self.assertTrue(response.context["library_mode"])

        scheduled = self.client.get(reverse("definition_review_list", args=[0]))
        self.assertNotContains(scheduled, "Photosynthesis")
        self.assertFalse(scheduled.context["library_mode"])

    def test_structured_add_does_not_reuse_different_item_with_same_title(self):
        unit = KnowledgeUnit.objects.create(
            subject=self.subject,
            title="Worked method for estimating permeability",
            knowledge_type=KnowledgeUnit.KnowledgeType.STEPS,
            active=True,
        )
        existing_steps = StepList.objects.create(
            knowledge_unit=unit,
            question="Worked method for estimating permeability",
        )
        StepItem.objects.create(
            step_list=existing_steps,
            text="A different manually entered step",
            order=1,
        )
        comparison_unit = KnowledgeUnit.objects.create(
            subject=self.subject,
            title="Two transport mechanisms compared",
            knowledge_type=KnowledgeUnit.KnowledgeType.COMPARISON,
            active=True,
        )
        existing_comparison = Comparison.objects.create(
            knowledge_unit=comparison_unit,
            name="Two transport mechanisms compared",
        )
        column_left = ComparisonColumn.objects.create(
            comparison=existing_comparison,
            name="Old left",
            order=1,
        )
        column_right = ComparisonColumn.objects.create(
            comparison=existing_comparison,
            name="Old right",
            order=2,
        )
        row = ComparisonRow.objects.create(
            comparison=existing_comparison,
            name="Old row",
            order=1,
        )
        ComparisonCell.objects.create(row=row, column=column_left, content="Old A")
        ComparisonCell.objects.create(row=row, column=column_right, content="Old B")

        _, scan_id = self.scan_structured()
        self.client.post(self.url, {
            "action": "add_steps_one", "scan_id": scan_id, "candidate_index": "0",
        })
        self.client.post(self.url, {
            "action": "add_comparison_one", "scan_id": scan_id, "candidate_index": "0",
        })

        self.assertEqual(StepList.objects.count(), 2)
        self.assertEqual(Comparison.objects.count(), 2)
        imported_steps = StepList.objects.exclude(pk=existing_steps.pk).get()
        imported_comparison = Comparison.objects.exclude(pk=existing_comparison.pk).get()
        self.assertEqual(imported_steps.steps.count(), 2)
        self.assertEqual(imported_comparison.columns.count(), 2)
        self.assertEqual(imported_comparison.rows.count(), 2)

    def test_structured_editor_can_correct_each_type_before_adding(self):
        _, scan_id = self.scan_structured()
        cases = {
            "list": {
                "title": "Corrected assumptions", "entry_text": ["First item", "Second item"],
                "entry_description": ["", ""],
            },
            "steps": {
                "title": "Corrected method", "entry_text": ["First step", "Second step"],
                "entry_description": ["Check inputs", "Check output"],
            },
            "note": {"title": "Corrected note", "content": "A corrected note with enough detail."},
            "comparison": {
                "title": "Corrected comparison", "column_name": ["Option A", "Option B"],
                "row_name": ["Speed"], "cell_left": ["Slow"], "cell_right": ["Fast"],
            },
        }
        for kind, changes in cases.items():
            editor = reverse("edit_pdf_suggestion", args=[self.subject.pk, kind, 0])
            preview = self.client.get(editor, {"scan_id": scan_id})
            self.assertEqual(preview.status_code, 200)
            self.assertContains(preview, "Review detected")
            response = self.client.post(editor, {"scan_id": scan_id, **changes})
            self.assertRedirects(response, self.url)
            self.assertIn("0", self.client.session[SESSION_KEY][{
                "list": "saved_lists", "steps": "saved_steps",
                "note": "saved_notes", "comparison": "saved_comparisons",
            }[kind]])
        self.assertEqual(BulletList.objects.get().question, "Corrected assumptions")
        self.assertEqual(StepList.objects.get().steps.first().description, "Check inputs")
        self.assertEqual(Note.objects.get().content, "A corrected note with enough detail.")
        self.assertEqual(Comparison.objects.get().columns.first().name, "Option A")

    def test_structured_import_rejects_stale_scan_and_is_atomic(self):
        _, scan_id = self.scan_structured()
        response = self.client.post(self.url, {"action": "add_list_all", "scan_id": "stale"})
        self.assertContains(response, "no longer available")
        session = self.client.session
        state = session[SESSION_KEY]
        state["scan"]["list_candidates"].append({"title": "Broken", "items": []})
        session[SESSION_KEY] = state
        session.save()
        response = self.client.post(self.url, {"action": "add_list_all", "scan_id": scan_id})
        self.assertContains(response, "needs between 1 and 20 entries")
        self.assertEqual(BulletList.objects.count(), 0)
        self.assertEqual(KnowledgeUnit.objects.count(), 0)

    def test_structured_editor_is_private_and_subject_scoped(self):
        _, scan_id = self.scan_structured()
        editor = reverse("edit_pdf_suggestion", args=[self.subject.pk, "list", 0])
        self.assertEqual(self.client.get(editor, {"scan_id": "stale"}).status_code, 302)
        self.assertEqual(self.client.get(reverse(
            "edit_pdf_suggestion", args=[self.student_subject.pk, "list", 0],
        ), {"scan_id": scan_id}).status_code, 404)
        self.client.force_login(self.student)
        self.assertRedirects(
            self.client.get(editor, {"scan_id": scan_id}), reverse("pricing")
        )
