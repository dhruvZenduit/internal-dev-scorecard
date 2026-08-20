#!/usr/bin/env node
/**
 * ZenduIT DevScope collector.
 *
 * Runs on a developer's own machine, reads local Claude session logs (JSONL) and
 * local Git metadata, and uploads them to the internal backend. It holds no
 * Anthropic API key: scoring happens server-side only.
 *
 *   node collect.js --project Zenduone --repo ../zenduone --role feature
 *
 * Nothing is sent until the payload has been shown and confirmed, unless --yes
 * is passed. Use --dry-run to write the payload to a file and send nothing.
 */
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import readline from 'node:readline';
import { execFileSync } from 'node:child_process';

const VERSION = '0.1.0';

// ------------------------------------------------------------------- arguments

function parseArgs(argv) {
  const args = { since: 14, maxSessions: 5 };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    const next = () => argv[++i];
    switch (a) {
      case '--project': args.project = next(); break;
      case '--repo': args.repo = next(); break;
      case '--role': args.role = next(); break;
      case '--name': args.name = next(); break;
      case '--email': args.email = next(); break;
      case '--server': args.server = next(); break;
      case '--token': args.token = next(); break;
      case '--since': args.since = Number(next()); break;
      case '--max-sessions': args.maxSessions = Number(next()); break;
      case '--logs': args.logs = next(); break;
      case '--session': args.session = next(); break;
      case '--out': args.out = next(); break;
      case '--dry-run': args.dryRun = true; break;
      case '--yes': case '-y': args.yes = true; break;
      case '--no-poll': args.noPoll = true; break;
      case '--help': case '-h': args.help = true; break;
      default:
        if (a.startsWith('--')) throw new Error(`Unknown flag: ${a}`);
    }
  }
  return args;
}

const HELP = `ZenduIT DevScope collector v${VERSION}

Required:
  --project <name>       Project this work belongs to (e.g. Zenduone)
  --repo <path>          Path to the git repo the work happened in

Identity (defaults to git config user.name / user.email):
  --name <name>          Your name
  --email <email>        Your work email — the stable identity in the audit
  --role <type>          feature | bugfix | mixed   (default: mixed)

Source and destination:
  --logs <dir>           Claude session log directory (default: auto-detect)
  --session <file>       Score one specific .jsonl session file
  --since <days>         Only sessions from the last N days (default: 14)
  --max-sessions <n>     Cap how many sessions are bundled (default: 5)
  --server <url>         Backend base URL (default: $DEVSCOPE_SERVER or http://localhost:4000)
  --token <token>        Collector token (default: $DEVSCOPE_TOKEN)

Behaviour:
  --dry-run              Build the payload, write it to disk, send nothing
  --out <file>           Where --dry-run writes (default: ./devscope-payload.json)
  --yes, -y              Skip the confirmation prompt
  --no-poll              Upload and exit without waiting for the score
  --help                 This message
`;

// --------------------------------------------------------------- session logs

/** Claude writes JSONL session logs per project directory. */
function candidateLogDirs() {
  const home = os.homedir();
  return [
    process.env.CLAUDE_SESSION_DIR,
    path.join(home, '.claude', 'projects'),
    path.join(home, 'Library', 'Application Support', 'Claude', 'projects'),
    path.join(home, 'AppData', 'Roaming', 'Claude', 'projects'),
    path.join(home, '.config', 'claude', 'projects'),
  ].filter(Boolean);
}

function findLogDir(explicit) {
  if (explicit) {
    if (!fs.existsSync(explicit)) throw new Error(`--logs directory does not exist: ${explicit}`);
    return explicit;
  }
  for (const dir of candidateLogDirs()) {
    if (fs.existsSync(dir)) return dir;
  }
  throw new Error(
    'No Claude session log directory found. Pass --logs <dir> explicitly.\nLooked in:\n  ' +
      candidateLogDirs().join('\n  ')
  );
}

function walkJsonl(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walkJsonl(full, out);
    else if (entry.isFile() && entry.name.endsWith('.jsonl')) out.push(full);
  }
  return out;
}

function collectSessionFiles({ logDir, session, sinceDays, maxSessions, repo }) {
  if (session) return [session];

  const cutoff = Date.now() - sinceDays * 86_400_000;
  // Claude encodes the project path in the directory name; match on the repo's
  // basename so an unrelated project's sessions are never picked up.
  const repoTag = path.basename(path.resolve(repo)).toLowerCase();

  const files = walkJsonl(logDir)
    .map((file) => ({ file, mtime: fs.statSync(file).mtimeMs }))
    .filter((f) => f.mtime >= cutoff)
    .filter((f) => f.file.toLowerCase().includes(repoTag))
    .sort((a, b) => b.mtime - a.mtime)
    .slice(0, maxSessions)
    .map((f) => f.file);

  if (!files.length) {
    throw new Error(
      `No session logs for "${repoTag}" in the last ${sinceDays} days under ${logDir}.\n` +
        'Widen with --since, or pass --session <file> to pick one explicitly.'
    );
  }
  return files;
}

/**
 * Render a JSONL session into readable transcript text. Tool payloads are
 * summarised rather than dropped: the scoring stages need to see that a tool ran
 * and what it touched, but not a megabyte of file contents.
 */
function renderTranscript(file) {
  const lines = fs.readFileSync(file, 'utf8').split('\n').filter((l) => l.trim());
  const parts = [];
  let turns = 0;
  let firstTs = null;
  let lastTs = null;

  for (const line of lines) {
    let rec;
    try {
      rec = JSON.parse(line);
    } catch {
      continue;
    }
    const ts = rec.timestamp || rec.created_at;
    if (ts) {
      firstTs = firstTs || ts;
      lastTs = ts;
    }

    const role = rec.role || rec.type || rec.message?.role;
    const content = rec.message?.content ?? rec.content;
    if (!role || content === undefined || content === null) continue;

    const rendered = renderContent(content);
    if (!rendered.trim()) continue;

    turns += 1;
    parts.push(`### ${String(role).toUpperCase()}\n${rendered}`);
  }

  if (!parts.length) throw new Error(`No readable turns in ${file}`);

  return {
    text: parts.join('\n\n'),
    turns,
    startedAt: firstTs,
    endedAt: lastTs,
  };
}

function renderContent(content) {
  if (typeof content === 'string') return truncate(content, 8000);
  if (!Array.isArray(content)) return truncate(JSON.stringify(content), 2000);

  return content
    .map((block) => {
      if (typeof block === 'string') return truncate(block, 8000);
      switch (block.type) {
        case 'text':
          return truncate(block.text || '', 8000);
        case 'thinking':
          // Reasoning traces are not part of what the developer decided.
          return '';
        case 'tool_use': {
          const input = JSON.stringify(block.input || {});
          return `[tool: ${block.name}] ${truncate(input, 600)}`;
        }
        case 'tool_result': {
          const body = typeof block.content === 'string' ? block.content : JSON.stringify(block.content || '');
          return `[tool result${block.is_error ? ' ERROR' : ''}] ${truncate(body, 600)}`;
        }
        default:
          return '';
      }
    })
    .filter(Boolean)
    .join('\n');
}

function truncate(s, max) {
  const str = String(s);
  if (str.length <= max) return str;
  return `${str.slice(0, max)}\n[... ${str.length - max} characters omitted by the collector ...]`;
}

// ---------------------------------------------------------------- git metadata

function git(repo, args, fallback = '') {
  try {
    return execFileSync('git', ['-C', repo, ...args], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
      maxBuffer: 16 * 1024 * 1024,
    }).trim();
  } catch {
    return fallback;
  }
}

function gitMetadata({ repo, email, sinceDays }) {
  if (!fs.existsSync(path.join(repo, '.git'))) {
    throw new Error(`${repo} is not a git repository (no .git directory).`);
  }
  const since = `${sinceDays} days ago`;
  const log = git(repo, ['log', '--author', email, '--since', since, '--pretty=%h|%ad|%s', '--date=short']);
  const commits = log
    ? log.split('\n').map((l) => {
        const [hash, date, ...rest] = l.split('|');
        return { hash, date, subject: rest.join('|') };
      })
    : [];

  const stat = git(repo, ['log', '--author', email, '--since', since, '--numstat', '--pretty=format:']);
  let added = 0;
  let removed = 0;
  const files = new Set();
  for (const line of stat.split('\n')) {
    const m = line.match(/^(\d+|-)\t(\d+|-)\t(.+)$/);
    if (!m) continue;
    if (m[1] !== '-') added += Number(m[1]);
    if (m[2] !== '-') removed += Number(m[2]);
    files.add(m[3]);
  }

  return {
    repo: path.basename(path.resolve(repo)),
    branch: git(repo, ['rev-parse', '--abbrev-ref', 'HEAD'], 'unknown'),
    head: git(repo, ['rev-parse', '--short', 'HEAD'], null),
    commits,
    commit_count: commits.length,
    files_touched: [...files].slice(0, 200),
    files_touched_count: files.size,
    lines_added: added,
    lines_removed: removed,
    lines_changed: added + removed,
    window_days: sinceDays,
  };
}

// -------------------------------------------------------------------- transport

async function post(url, token, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json', authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    json = { raw: text };
  }
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText}: ${json.error || json.raw || 'upload failed'}`);
  }
  return json;
}

async function pollStatus(server, token, uploadId) {
  const url = `${server}/api/upload/${uploadId}`;
  process.stdout.write('Scoring');
  for (let i = 0; i < 120; i += 1) {
    await new Promise((r) => setTimeout(r, 5000));
    const res = await fetch(url, { headers: { authorization: `Bearer ${token}` } });
    if (!res.ok) {
      process.stdout.write('\n');
      throw new Error(`Status check failed: ${res.status} ${res.statusText}`);
    }
    const row = await res.json();
    if (row.status === 'scored') {
      process.stdout.write('\n');
      return row;
    }
    if (row.status === 'failed') {
      process.stdout.write('\n');
      throw new Error(`Scoring failed server-side: ${row.error}`);
    }
    process.stdout.write('.');
  }
  process.stdout.write('\n');
  throw new Error('Timed out waiting for scoring. The run may still finish — check the dashboard.');
}

function confirm(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  return new Promise((resolve) => {
    rl.question(question, (answer) => {
      rl.close();
      resolve(/^y(es)?$/i.test(answer.trim()));
    });
  });
}

// ------------------------------------------------------------------------ main

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) {
    console.log(HELP);
    return;
  }

  if (!args.project) throw new Error('--project is required. See --help.');
  if (!args.repo) throw new Error('--repo is required. See --help.');
  const repo = path.resolve(args.repo);

  const email = (args.email || git(repo, ['config', 'user.email'])).trim().toLowerCase();
  const name = (args.name || git(repo, ['config', 'user.name']) || email).trim();
  if (!email) throw new Error('Could not determine your email. Pass --email.');

  const role = args.role || 'mixed';
  if (!['feature', 'bugfix', 'mixed'].includes(role)) {
    throw new Error("--role must be 'feature', 'bugfix' or 'mixed'.");
  }

  const server = (args.server || process.env.DEVSCOPE_SERVER || 'http://localhost:4000').replace(/\/$/, '');
  const token = args.token || process.env.DEVSCOPE_TOKEN || '';

  const logDir = args.session ? path.dirname(path.resolve(args.session)) : findLogDir(args.logs);
  const files = collectSessionFiles({
    logDir,
    session: args.session ? path.resolve(args.session) : null,
    sinceDays: args.since,
    maxSessions: args.maxSessions,
    repo,
  });

  const gitMeta = gitMetadata({ repo, email, sinceDays: args.since });

  const sessions = files.map((file) => {
    const rendered = renderTranscript(file);
    return {
      session_date: rendered.endedAt || new Date(fs.statSync(file).mtimeMs).toISOString(),
      transcript: rendered.text,
      git: { ...gitMeta, session_file: path.basename(file) },
      _turns: rendered.turns,
      _chars: rendered.text.length,
      _file: file,
    };
  });

  const payload = {
    collector_version: VERSION,
    developer: { name, email, role_type: role },
    project: { name: args.project },
    session: { git_commit_ref: gitMeta.head },
    metrics: {
      transcript_turns: sessions.reduce((n, s) => n + s._turns, 0),
      lines_changed: gitMeta.lines_changed,
    },
    sessions: sessions.map(({ _turns, _chars, _file, ...keep }) => keep),
  };

  console.log('\nDevScope collector — what will be sent\n');
  console.log(`  developer      ${name} <${email}>  (role: ${role})`);
  console.log(`  project        ${args.project}`);
  console.log(`  repo           ${gitMeta.repo} @ ${gitMeta.branch} (${gitMeta.head})`);
  console.log(`  git window     last ${args.since} days — ${gitMeta.commit_count} commits, ${gitMeta.lines_changed} lines changed`);
  console.log(`  sessions       ${sessions.length}`);
  for (const s of sessions) {
    console.log(`    - ${path.basename(s._file)}  ${s._turns} turns, ${s._chars.toLocaleString()} chars`);
  }
  console.log(`  destination    ${args.dryRun ? '(dry run — nothing is sent)' : server + '/api/upload'}`);
  console.log('');

  if (args.dryRun) {
    const out = path.resolve(args.out || 'devscope-payload.json');
    fs.writeFileSync(out, JSON.stringify(payload, null, 2));
    console.log(`Wrote payload to ${out}. Nothing was uploaded.`);
    return;
  }

  if (!token) throw new Error('No collector token. Pass --token or set DEVSCOPE_TOKEN.');
  if (!args.yes && !(await confirm('Upload this to the internal DevScope server? [y/N] '))) {
    console.log('Cancelled. Nothing was sent.');
    return;
  }

  const result = await post(`${server}/api/upload`, token, payload);
  if (result.duplicate) {
    console.log(`Already submitted (upload ${result.upload_id}, status ${result.status}). Nothing re-scored.`);
    return;
  }
  console.log(`Uploaded. upload_id=${result.upload_id} session_id=${result.session_id} tier=${result.task_tier}`);

  if (args.noPoll) return;
  const done = await pollStatus(server, token, result.upload_id);
  console.log(`Scored. session_id=${done.session_id} — results are in the dashboard.`);
}

main().catch((err) => {
  console.error(`\nCollector failed: ${err.message}`);
  process.exitCode = 1;
});
