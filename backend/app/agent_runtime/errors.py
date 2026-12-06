"""Machine-readable validation failures; codes never contain model/source text."""


class ContractViolation(ValueError):
    CODES = {
        'missing_claims',
        'source_scope_mismatch',
        'unsupported_quote',
        'unsupported_number',
        'ambiguous_campus',
        'incomplete_program_coverage',
        'requirement_coverage',
        'unsupported_binding',
        'unsupported_polarity',
        'unsupported_comparison',
    }

    def __init__(self, code):
        if code not in self.CODES:
            raise ValueError('Unknown contract violation code.')
        self.code = code
        super().__init__('输出未通过证据校验：' + code)
