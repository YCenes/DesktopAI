"""Non-executing, bounded candidate diagnosis; never grants capability or creates plans."""
from nova.domain.planning import parse_candidate, GroundingError


def diagnose_candidate(text, goal):
    result = dict(strict_candidate_valid=None, semantic_grounding_valid=None, candidate=None)
    try:
        candidate = parse_candidate(text, goal)
    except GroundingError:
        return dict(result, strict_candidate_valid=True, semantic_grounding_valid=False)
    except (ValueError, TypeError, RecursionError):
        return dict(result, strict_candidate_valid=False)
    # parse_candidate applies strict shapes, known tools/args/dependencies/conditions
    # and independent grounding. Retain only validated plan fields, never an error
    # message, free-form refusal reason, raw JSON or other model content.
    if candidate['kind'] != 'plan':
        return dict(result, strict_candidate_valid=True, semantic_grounding_valid=False)
    return dict(strict_candidate_valid=True, semantic_grounding_valid=True, candidate=candidate)
