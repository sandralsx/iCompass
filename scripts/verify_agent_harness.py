"""Reproducible engineering checks with machine-readable, denominator-based results."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MODULES = [
    'test_business_skills',
    'test_agent_workflow',
    'test_writing_chat_agent',
    'test_workflow',
    'test_background_editor',
    'test_resume_import',
    'test_resume_reading',
    'test_workspace_polish',
    'test_material_checklist',
    'test_application_workspace',
    'test_context_memory',
    'test_recovery_queue',
    'test_research_mcp',
    'test_grounding',
    'test_semantic_boundaries',
    'test_semantic_api',
    'test_semantic_pipeline',
    'test_semantic_extraction',
]


def main(report_path):
    (ROOT / '.tmp').mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='engineering-harness-', dir=ROOT / '.tmp'))
    xml = folder / 'pytest.xml'
    env = {
        **os.environ,
        'DATABASE_URL': 'sqlite:///' + str(folder / 'bootstrap.sqlite'),
        'QS_RANKINGS_DB': str(folder / 'no-rankings.sqlite'),
        'CATALOG_AUTO_REFRESH': '0',
        'PYTHONDONTWRITEBYTECODE': '1',
        'ICOMPASS_RESEARCH_ENGINE': 'legacy',
        'ICOMPASS_EXECUTION_MODE': 'inline',
        'ICOMPASS_RESEARCH_TRANSPORT': 'local',
    }
    env.pop('DEEPSEEK_API_KEY', None)
    command = [
        sys.executable,
        '-m',
        'pytest',
        '-q',
        *[f'tests/{m}.py' for m in MODULES],
        '--basetemp',
        str(folder / 'pytest-temp'),
        '--junitxml',
        str(xml),
    ]
    result = subprocess.run(command, cwd=ROOT / 'backend', env=env)
    cases = ET.parse(xml).findall('.//testcase') if xml.exists() else []
    failed = [
        c.attrib['name']
        for c in cases
        if c.find('failure') is not None or c.find('error') is not None
    ]
    skipped = [c.attrib['name'] for c in cases if c.find('skipped') is not None]
    groups = {m: {'passed': 0, 'failed': 0, 'skipped': 0} for m in MODULES}
    for case in cases:
        module = case.attrib.get('classname', '').split('.')[-1]
        outcome = (
            'failed'
            if case.find('failure') is not None or case.find('error') is not None
            else 'skipped'
            if case.find('skipped') is not None
            else 'passed'
        )
        if module in groups:
            groups[module][outcome] += 1
    report = {
        'status': 'passed' if result.returncode == 0 and cases else 'failed',
        'suite': 'agent-engineering-v2',
        'model_api_calls': 0,
        'synthetic_fixtures': True,
        'total': len(cases),
        'passed': len(cases) - len(failed) - len(skipped),
        'failed': failed,
        'skipped': skipped,
        'groups': groups,
        'junit_xml': str(xml),
        'enforced_contracts': [
            'task dependencies and single-worker progress',
            'workspace and role scope',
            'source ownership and requirement coverage',
            'latest input guards and explicit draft acceptance',
            'context budget and extractive fallback',
            'lease fencing and cancellation',
            'MCP schemas and process cleanup',
        ],
        'not_measured': [
            'real model answer quality',
            'semantic citation entailment',
            'admission prediction',
            'production throughput',
        ],
        'fault_replay_command': 'backend/.venv/Scripts/python.exe scripts/replay_agents.py',
    }
    target = Path(report_path) if report_path else folder / 'quality-report.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(str(target), flush=True)
    raise SystemExit(0 if report['status'] == 'passed' else 1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--report', type=Path)
    main(parser.parse_args().report)
