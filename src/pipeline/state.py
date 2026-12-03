from typing import TypedDict, List, Dict, Any


class PipelineState(TypedDict, total=False):
    source: Dict[str, Any]
    run_id: str
    raw_items: List[Dict[str, Any]]
    clean_items: List[Dict[str, Any]]
    relevant_items: List[Dict[str, Any]]
    embedded_items: List[Dict[str, Any]]
    stored_items: List[Dict[str, Any]]
    grouped_items: List[Dict[str, Any]]
    extracted_cases: List[Dict[str, Any]]
    stats: Dict[str, int]
    errors: List[str]
