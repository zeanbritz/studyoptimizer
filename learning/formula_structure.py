def walk_formula_elements(elements):
    """Yield every component in display order, including nested groups."""
    if not isinstance(elements, list):
        return
    for element in elements:
        if not isinstance(element, dict):
            continue
        yield element
        if element.get("type") == "fraction":
            yield from walk_formula_elements(element.get("numerator"))
            yield from walk_formula_elements(element.get("denominator"))
        elif element.get("type") == "radical":
            yield from walk_formula_elements(element.get("radicand"))
