#!/usr/bin/env python3
"""Run every test suite and collect the reports in test_reports/.

    python3 run_tests.py                 # backend + frontend unit + E2E
    python3 run_tests.py --fast          # backend without the live-gunicorn concurrency suite
    python3 run_tests.py --skip-e2e      # backend + Jest only

Suites:
  backend   Django tests in the Docker test stack (docker-compose.test.yml: Postgres + Redis on tmpfs)
  frontend  Jest + React Testing Library unit tests, JUnit XML via jest-junit
  e2e       Playwright against a fresh `filevault-e2e` Docker stack on port 8800

Output (overwritten on each run):
  test_reports/index.html       every suite and test case in one page
  test_reports/TEST_REPORT.md   summary and failures
  test_reports/<suite>/junit.xml, output.log
  test_reports/e2e/html/        Playwright's own report (traces and screenshots on failure)

Exits 1 if any suite fails. Needs Docker and `npm install` in frontend/.
"""
import argparse
import html
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(ROOT, 'backend')
FRONTEND = os.path.join(ROOT, 'frontend')
REPORTS = os.path.join(ROOT, 'test_reports')
SUITES = ('backend', 'frontend', 'e2e')
TITLES = {'backend': 'Backend (Django)', 'frontend': 'Frontend unit (Jest)', 'e2e': 'End to end (Playwright)'}


def port_free(port):
    with socket.socket() as sock:
        return sock.connect_ex(('127.0.0.1', port)) != 0


def run(suite, command, cwd, env):
    """Run one suite, teeing its output to <suite>/output.log."""
    out_dir = os.path.join(REPORTS, suite)
    log_path = os.path.join(out_dir, 'output.log')
    print(f'\n=== {TITLES[suite]}: {" ".join(command)}', flush=True)
    started = time.monotonic()
    with open(log_path, 'w', encoding='utf-8') as log:
        process = subprocess.Popen(command, cwd=cwd, env={**os.environ, **env}, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
        for line in process.stdout:
            sys.stdout.write(line)
            log.write(line)
        process.wait()
    return process.returncode, time.monotonic() - started


def run_backend(args):
    compose = ['docker', 'compose', '-f', 'docker-compose.test.yml']
    command = compose + ['run', '--rm', '--build', 'tests']
    if args.fast:
        command += ['--exclude-tag', 'concurrency']
    os.makedirs(os.path.join(REPORTS, 'backend'), exist_ok=True)
    try:
        return run('backend', command, ROOT, {})
    finally:
        subprocess.run(compose + ['down', '-v'], cwd=ROOT, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_frontend(args):
    command = ['npx', 'react-scripts', 'test', '--watchAll=false',
               '--reporters=default', '--reporters=jest-junit']
    return run('frontend', command, FRONTEND, {
        'CI': 'true',
        'JEST_JUNIT_OUTPUT_DIR': os.path.join(REPORTS, 'frontend'),
        'JEST_JUNIT_OUTPUT_NAME': 'junit.xml',
        'JEST_JUNIT_CLASSNAME': '{classname}',
        'JEST_JUNIT_TITLE': '{title}',
        'JEST_JUNIT_SUITE_NAME': '{filepath}',
    })


def run_e2e(args):
    return run('e2e', ['npx', 'playwright', 'test'], FRONTEND,
               {'E2E_REPORT_DIR': os.path.join(REPORTS, 'e2e')})


def parse_junit(path):
    """Test cases from a JUnit XML file as dicts (suite, name, status, seconds, message)."""
    if not os.path.exists(path):
        return None
    root = ET.parse(path).getroot()
    cases = []
    for suite in root.iter('testsuite'):
        for case in suite.findall('testcase'):
            status, message = 'passed', ''
            for tag in ('failure', 'error'):
                node = case.find(tag)
                if node is not None:
                    status = 'failed'
                    message = (node.get('message') or node.text or '').strip()
            if case.find('skipped') is not None:
                status = 'skipped'
            cases.append({
                'suite': case.get('classname') or suite.get('name') or '',
                'name': case.get('name') or '',
                'status': status,
                'seconds': float(case.get('time') or 0),
                'message': message,
            })
    return cases


def summarize(cases):
    counts = {status: sum(1 for c in cases if c['status'] == status) for status in ('passed', 'failed', 'skipped')}
    counts['total'] = len(cases)
    return counts


def result_label(result):
    if result['skipped_reason']:
        return 'SKIPPED'
    if result['returncode'] != 0 or result['counts']['failed']:
        return 'FAIL'
    return 'PASS'


def write_markdown(results, meta):
    lines = [
        '# Test report', '',
        f"Generated {meta['date']} on {meta['machine']}. Command: `{meta['command']}`.", '',
        '| Suite | Result | Tests | Passed | Failed | Skipped | Duration |',
        '|---|---|---|---|---|---|---|',
    ]
    for suite, result in results.items():
        counts = result['counts']
        if result['skipped_reason']:
            lines.append(f"| {TITLES[suite]} | SKIPPED ({result['skipped_reason']}) | | | | | |")
            continue
        lines.append(f"| {TITLES[suite]} | {result_label(result)} | {counts['total']} | {counts['passed']} | "
                     f"{counts['failed']} | {counts['skipped']} | {result['seconds']:.0f} s |")
    lines += ['', 'Every test case is listed in [index.html](index.html). Raw output and JUnit XML are in each '
              "suite's folder; Playwright's own report is in [e2e/html/](e2e/html/index.html).", '']

    failures = [(suite, case) for suite, result in results.items() for case in result['cases'] if case['status'] == 'failed']
    broken = [suite for suite, result in results.items()
              if not result['skipped_reason'] and result['returncode'] != 0 and not result['counts']['failed']]
    if failures or broken:
        lines += ['## Failures', '']
        for suite, case in failures:
            first_line = case['message'].splitlines()[0] if case['message'] else ''
            lines.append(f"- {TITLES[suite]}: `{case['suite']}` > {case['name']}: {first_line}")
        for suite in broken:
            lines.append(f"- {TITLES[suite]}: exited with code {results[suite]['returncode']} "
                         f"(see `{suite}/output.log`)")
        lines.append('')
    with open(os.path.join(REPORTS, 'TEST_REPORT.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))


def write_html(results, meta):
    esc = html.escape
    rows, sections = [], []
    for suite, result in results.items():
        counts, label = result['counts'], result_label(result)
        detail = esc(result['skipped_reason']) if result['skipped_reason'] else (
            f"{counts['total']} tests, {counts['passed']} passed, {counts['failed']} failed, "
            f"{counts['skipped']} skipped, {result['seconds']:.0f} s")
        rows.append(f'<tr><td><a href="#{suite}">{esc(TITLES[suite])}</a></td>'
                    f'<td><span class="tag {label.lower()}">{label}</span></td><td>{detail}</td></tr>')
        cases = sorted(result['cases'], key=lambda c: (c['status'] != 'failed', c['suite'], c['name']))
        body = ''.join(
            f'<tr class="{c["status"]}"><td>{esc(c["suite"])}</td><td>{esc(c["name"])}'
            + (f'<pre>{esc(c["message"][:4000])}</pre>' if c['message'] else '')
            + f'</td><td><span class="tag {c["status"]}">{c["status"]}</span></td>'
              f'<td class="num">{c["seconds"]:.2f}</td></tr>'
            for c in cases)
        extra = ' &middot; <a href="e2e/html/index.html">Playwright report</a>' if suite == 'e2e' else ''
        sections.append(
            f'<section id="{suite}"><h2>{esc(TITLES[suite])}</h2>'
            f'<p class="muted"><a href="{suite}/output.log">output.log</a> &middot; '
            f'<a href="{suite}/junit.xml">junit.xml</a>{extra}</p>'
            + (f'<table><thead><tr><th>Group</th><th>Test</th><th>Result</th><th class="num">Seconds</th></tr>'
               f'</thead><tbody>{body}</tbody></table>' if cases else '<p class="muted">No test cases recorded.</p>')
            + '</section>')

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Test Report</title>
<style>
:root {{ --bg:#fff; --fg:#1f2328; --muted:#656d76; --line:#d0d7de; --pass:#1a7f37; --fail:#cf222e; --skip:#9a6700; --row:#f6f8fa; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#0d1117; --fg:#e6edf3; --muted:#8d96a0; --line:#30363d; --pass:#3fb950; --fail:#f85149; --skip:#d29922; --row:#161b22; }} }}
body {{ background:var(--bg); color:var(--fg); font:14px/1.5 system-ui,sans-serif; margin:0 auto; max-width:1100px; padding:24px 16px; }}
a {{ color:inherit; }} .muted {{ color:var(--muted); }}
table {{ border-collapse:collapse; width:100%; margin:8px 0 24px; }}
th, td {{ border-bottom:1px solid var(--line); padding:6px 8px; text-align:left; vertical-align:top; word-break:break-word; }}
tbody tr:nth-child(even) {{ background:var(--row); }} .num {{ text-align:right; white-space:nowrap; }}
.tag {{ font-weight:600; font-size:12px; text-transform:uppercase; }}
.pass, .passed {{ color:var(--pass); }} .fail, .failed {{ color:var(--fail); }} .skipped {{ color:var(--skip); }}
pre {{ white-space:pre-wrap; font-size:12px; color:var(--fail); margin:4px 0 0; }}
</style></head><body>
<h1>Test report</h1>
<p class="muted">Generated {esc(meta['date'])} on {esc(meta['machine'])}. Command: <code>{esc(meta['command'])}</code></p>
<table><thead><tr><th>Suite</th><th>Result</th><th>Details</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
{''.join(sections)}
</body></html>
"""
    with open(os.path.join(REPORTS, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fast', action='store_true', help='skip the backend live-gunicorn concurrency suite')
    parser.add_argument('--skip-backend', action='store_true')
    parser.add_argument('--skip-frontend', action='store_true')
    parser.add_argument('--skip-e2e', action='store_true')
    args = parser.parse_args()

    runners = {'backend': run_backend, 'frontend': run_frontend, 'e2e': run_e2e}
    results = {}
    for suite in SUITES:
        skipped_reason = 'skipped by option' if getattr(args, f'skip_{suite}') else ''
        out_dir = os.path.join(REPORTS, suite)
        if not skipped_reason:
            shutil.rmtree(out_dir, ignore_errors=True)
            os.makedirs(out_dir)

        returncode, seconds, cases = 0, 0.0, []
        e2e_port = int(os.environ.get('E2E_PORT', 8800))
        if suite == 'e2e' and not skipped_reason and not port_free(e2e_port):
            skipped_reason = f'port {e2e_port} in use; free it or set E2E_PORT'
        if not skipped_reason:
            returncode, seconds = runners[suite](args)
            cases = parse_junit(os.path.join(out_dir, 'junit.xml')) or []
        results[suite] = {'returncode': returncode, 'seconds': seconds, 'cases': cases,
                          'counts': summarize(cases), 'skipped_reason': skipped_reason}

    meta = {
        'date': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
        'machine': f'{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, Python {platform.python_version()}',
        'command': 'run_tests.py ' + ' '.join(sys.argv[1:]),
    }
    write_markdown(results, meta)
    write_html(results, meta)

    print('\n=== Summary')
    for suite, result in results.items():
        counts = result['counts']
        reason = f" ({result['skipped_reason']})" if result['skipped_reason'] else ''
        print(f"{TITLES[suite]:<26} {result_label(result):<8} {counts['passed']}/{counts['total']} passed{reason}")
    print(f'Reports: {os.path.relpath(REPORTS, os.getcwd())}/index.html')
    failed = any(result_label(r) == 'FAIL' for r in results.values())
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
