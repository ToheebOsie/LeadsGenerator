from leadfinder.qualify import normalise_qualification, qualify_rules


def _evidence(text):
    return {
        'buying_intent': 'paid beta reader' if 'paid beta reader' in text else '',
        'service_fit': 'beta reader' if 'beta reader' in text else '',
        'problem_specificity': "my novel's middle is dragging" if "my novel's middle is dragging" in text else ('my novel' if 'my novel' in text else ''),
        'willingness_to_pay': 'paid' if 'paid' in text else '',
        'readiness_urgency': 'publish next month' if 'publish next month' in text else '',
        'author_location': 'I am based in Canada' if 'I am based in Canada' in text else '',
    }


def _model_result(text, *, intent='explicit_request', confidence=0.95):
    return {
        'service_match': 'Beta Reading',
        'intent': intent,
        'summary': 'Model-proposed paid beta reading lead.',
        'score_breakdown': {
            'explicit_buying_intent': 30,
            'service_fit': 25,
            'problem_specificity': 15,
            'willingness_to_pay': 15,
            'readiness_urgency': 10,
            'target_market_fit': 5,
        },
        'evidence_quotes': _evidence(text),
        'confidence': confidence,
        'score': 100,  # Must be ignored; local score is recomputed.
        'notification_eligible': True,  # Must also be ignored.
    }


def test_clear_paid_beta_request_is_a_qualified_lead():
    text = "I am seeking a paid beta reader because my novel's middle is dragging; I am based in Canada and plan to publish next month."
    result = normalise_qualification(_model_result(text), text)
    assert result['qualification_classification'] == 'qualified_lead'
    assert result['notification_eligible'] is True
    # 'paid beta reader' establishes the paid service request, not separate
    # affirmative evidence that the author has a budget or will pay.
    assert result['score'] == 85
    assert result['score_breakdown']['willingness_to_pay'] == 0
    assert result['score_breakdown']['target_market_fit'] == 5


def test_generic_beta_reader_request_is_only_a_potential_client():
    text = 'I need a beta reader for my novel.'
    result = normalise_qualification(_model_result(text), text)
    assert result['qualification_classification'] == 'potential_client'
    assert result['notification_eligible'] is False
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0
    assert 'paid buying intent' in result['qualification_block_reason']


def test_contradictory_unclear_model_output_cannot_be_notified():
    text = 'My novel has a pacing problem, but I am not seeking a beta reader.'
    result = normalise_qualification(_model_result(text, intent='unclear'), text)
    assert result['qualification_classification'] == 'not_qualified'
    assert result['notification_eligible'] is False
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0


def test_non_verbatim_or_fabricated_quotes_cannot_support_scores():
    text = 'I need a beta reader for my novel.'
    result_data = _model_result(text)
    result_data['evidence_quotes']['buying_intent'] = 'I am willing to pay for a professional beta reader'
    result_data['evidence_quotes']['service_fit'] = 'developmental editor'
    result = normalise_qualification(result_data, text)
    assert result['qualification_classification'] != 'qualified_lead'
    assert result['notification_eligible'] is False
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['service_fit'] == 0


def test_low_confidence_result_is_not_auto_notified_even_with_strong_quotes():
    text = "I am seeking a paid beta reader because my novel's middle is dragging; I am based in Canada and plan to publish next month."
    result = normalise_qualification(_model_result(text, confidence=0.2), text)
    assert result['qualification_classification'] == 'potential_client'
    assert result['notification_eligible'] is False
    assert result['qualification_review_required'] is True
    assert 'Confidence below' in result['qualification_block_reason']


def test_rules_provider_does_not_promote_free_beta_swap():
    result = qualify_rules('I need a free beta reader for my novel and can swap reads in return.')
    assert result['qualification_classification'] == 'not_qualified'
    assert result['intent'] == 'free_exchange'
    assert result['notification_eligible'] is False
    assert result['score'] <= 35


def test_rules_provider_blocks_negated_editor_need():
    result = qualify_rules("I don't need an editor for my novel anymore; I have finished revisions.")
    assert result['qualification_classification'] == 'not_qualified'
    assert result['notification_eligible'] is False
    assert result['score'] == 0


def test_rules_provider_blocks_editor_self_promotion():
    result = qualify_rules('I am a developmental editor and I offer developmental editing services to authors.')
    assert result['qualification_classification'] == 'not_qualified'
    assert result['notification_eligible'] is False
    assert result['score'] == 0


def test_rules_provider_can_recognise_clear_paid_professional_request():
    result = qualify_rules('I am looking to hire a developmental editor for my novel.')
    assert result['qualification_classification'] == 'qualified_lead'
    assert result['notification_eligible'] is True
    assert result['score'] >= 60


def test_rules_provider_keeps_ambiguous_beta_reader_recruitment_as_potential():
    result = qualify_rules('I need a beta reader for my novel.')
    assert result['qualification_classification'] == 'potential_client'
    assert result['notification_eligible'] is False


def test_negated_payment_cannot_supply_buying_or_willingness_scores():
    text = 'I am looking to hire a developmental editor for my novel, but I am not willing to pay.'
    result_data = _model_result(text)
    result_data['service_match'] = 'Developmental Editing'
    result_data['evidence_quotes'] = {
        'buying_intent': 'looking to hire a developmental editor',
        'service_fit': 'developmental editor',
        'problem_specificity': 'my novel',
        'willingness_to_pay': 'not willing to pay',
        'readiness_urgency': '',
        'author_location': '',
    }
    result = normalise_qualification(result_data, text)
    assert result['qualification_classification'] == 'not_qualified'
    assert result['notification_eligible'] is False
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0


def test_readiness_points_require_actual_deadline_or_urgency_evidence():
    text = 'I am seeking a paid beta reader for my novel.'
    result_data = _model_result(text)
    result_data['evidence_quotes']['readiness_urgency'] = 'my novel'
    result = normalise_qualification(result_data, text)
    assert result['score_breakdown']['readiness_urgency'] == 0


def test_readiness_points_accept_a_verifiable_deadline_quote():
    text = 'I am seeking a paid beta reader for my novel; I plan to publish next month.'
    result_data = _model_result(text)
    result_data['evidence_quotes']['readiness_urgency'] = 'publish next month'
    result = normalise_qualification(result_data, text)
    assert result['score_breakdown']['readiness_urgency'] == 10


def test_non_integer_scores_and_boolean_confidence_are_not_trusted():
    text = 'I am seeking a paid beta reader because my novel\'s middle is dragging.'
    result_data = _model_result(text, confidence=True)
    result_data['score_breakdown'] = {
        'explicit_buying_intent': '30',
        'service_fit': 25.0,
        'problem_specificity': True,
        'willingness_to_pay': '15',
        'readiness_urgency': 0,
        'target_market_fit': 0,
    }
    result = normalise_qualification(result_data, text)
    assert result['confidence'] == 0.0
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['service_fit'] == 0
    assert result['score_breakdown']['problem_specificity'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0
    assert result['notification_eligible'] is False


def test_rules_provider_rejects_unpaid_and_no_budget_requests():
    for text in (
        'I need a beta reader for my novel but I have no budget.',
        'I need a beta reader, but I cannot pay anyone.',
        'I am looking for unpaid alpha readers for my draft.',
    ):
        result = qualify_rules(text)
        assert result['qualification_classification'] == 'not_qualified'
        assert result['notification_eligible'] is False


def test_negated_free_request_is_not_mislabelled_as_a_free_exchange():
    result = qualify_rules("I don't want a free beta reader for my novel.")
    assert result['intent'] != 'free_exchange'
    assert result['notification_eligible'] is False


def test_rules_provider_blocks_beta_reader_self_promotion():
    result = qualify_rules('I am a paid beta reader and I offer beta reading services to authors.')
    assert result['qualification_classification'] == 'not_qualified'
    assert result['notification_eligible'] is False
    assert result['score'] == 0


def test_willingness_to_pay_points_require_an_affirmative_budget_quote():
    text = 'I am seeking a paid beta reader for my novel; I can pay $300.'
    result_data = _model_result(text)
    result_data['evidence_quotes']['willingness_to_pay'] = 'I can pay $300'
    result = normalise_qualification(result_data, text)
    assert result['score_breakdown']['willingness_to_pay'] == 15



def test_free_negation_does_not_hide_a_separate_positive_swap_offer():
    from leadfinder.qualify import _is_free_exchange
    text = "I don't want a free beta reader, but I can swap reads with another author."
    assert _is_free_exchange(text) is True


def test_rules_provider_treats_unpriced_assessment_request_as_potential_client():
    result = qualify_rules('I need someone to assess my manuscript.')
    assert result['qualification_classification'] == 'potential_client'
    assert result['notification_eligible'] is False


def test_rules_provider_treats_specific_story_problem_as_potential_client():
    result = qualify_rules("My novel's middle is dragging and I don't know what to revise.")
    assert result['qualification_classification'] == 'potential_client'
    assert result['service_match'] in {'Developmental Editing', 'Manuscript Diagnostic'}
    assert result['notification_eligible'] is False


def test_rules_provider_recognises_feedback_reconciliation_as_potential_client():
    result = qualify_rules("I've had feedback but don't know how to use it in my novel.")
    assert result['qualification_classification'] == 'potential_client'
    assert result['service_match'] == 'Manuscript Diagnostic'
    assert result['notification_eligible'] is False


def test_verified_commercial_quote_overrides_model_problem_discussion_label():
    text = 'I am seeking a paid beta reader because my novel is not engaging.'
    result_data = _model_result(text, intent='problem_discussion')
    result = normalise_qualification(result_data, text)
    assert result['intent'] == 'explicit_request'
    assert result['qualification_classification'] == 'qualified_lead'
    assert result['notification_eligible'] is True


def test_generic_manuscript_problem_cannot_claim_full_problem_specificity():
    text = 'I am seeking a paid beta reader because my story has a problem.'
    result_data = _model_result(text)
    result_data['evidence_quotes']['problem_specificity'] = 'my story has a problem'
    result = normalise_qualification(result_data, text)
    assert result['score_breakdown']['problem_specificity'] <= 5


def test_specific_story_problem_can_receive_full_problem_specificity():
    text = "I am seeking a paid beta reader because my novel's middle is dragging."
    result_data = _model_result(text)
    result_data['evidence_quotes']['problem_specificity'] = "my novel's middle is dragging"
    result = normalise_qualification(result_data, text)
    assert result['score_breakdown']['problem_specificity'] == 15
