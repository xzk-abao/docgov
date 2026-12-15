#!/usr/bin/env node
/**
 * Agent 编辑钩子：找到项目里由 docgov 托管的 scripts/docgov_hook.py 并执行。
 *
 * Claude Code 与 Codex 共用同一套 PostToolUse 事件协议；没有接入 docgov 的项目
 * 静默跳过。防抖和体检逻辑在 Python 侧，这里只负责定位项目与转交原始 JSON。
 */

const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const EDIT_TOOLS = new Set([
  'write',
  'edit',
  'multiedit',
  'notebookedit',
  'apply_patch',
  'applypatch',
  'apply-patch',
]);

function debug(message) {
  const file = process.env.DOCGOV_HOOK_LOG;
  if (!file) return;
  try {
    fs.appendFileSync(file, `${new Date().toISOString()} ${message}\n`, 'utf8');
  } catch {
    // 调试日志失败不影响主流程
  }
}

function findProjectRoot(start) {
  let dir = path.resolve(start);
  while (true) {
    if (fs.existsSync(path.join(dir, 'scripts', 'docgov_hook.py'))) return dir;
    const parent = path.dirname(dir);
    if (parent === dir) return null;
    dir = parent;
  }
}

function hasEditInput(input) {
  if (input && Array.isArray(input.files)) return true;
  const toolInput = input && input.tool_input;
  if (!toolInput || typeof toolInput !== 'object') return false;
  for (const key of ['file_path', 'filePath', 'path', 'notebook_path', 'files', 'patch']) {
    if (key in toolInput) return true;
  }
  return false;
}

let raw = '';
process.stdin.on('data', (chunk) => (raw += chunk));
process.stdin.on('end', () => {
  try {
    let input = {};
    try {
      input = JSON.parse(raw || '{}');
    } catch {
      input = {};
    }
    const toolName = String((input && input.tool_name) || '').toLowerCase();
    if (!EDIT_TOOLS.has(toolName) && !hasEditInput(input)) {
      debug(`skip tool: ${toolName || '(unknown)'}`);
      process.exit(0);
    }

    const start = (input && input.cwd) || process.env.CLAUDE_PROJECT_DIR || process.cwd();
    const root = findProjectRoot(start);
    if (!root) {
      debug(`skip: no scripts/docgov_hook.py under ${start}`);
      process.exit(0);
    }

    const env = { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' };
    const candidates = process.env.PYTHON ? [process.env.PYTHON] : ['python', 'python3'];
    let notFound = null;
    for (const python of candidates) {
      try {
        execFileSync(python, [path.join(root, 'scripts', 'docgov_hook.py'), '--hook'], {
          cwd: root,
          input: raw,
          encoding: 'utf8',
          env,
          stdio: ['pipe', 'pipe', 'pipe'],
          timeout: 30_000,
        });
        debug(`ok: ${root}`);
        process.exit(0);
      } catch (error) {
        if (error && error.code === 'ENOENT') {
          notFound = error;
          continue;
        }
        const output = `${error.stdout || ''}${error.stderr || ''}`.trim();
        debug(`fail: ${root}\n${output}`);
        if (output) process.stderr.write(`${output}\n`);
        process.stderr.write('文档体检未通过：先修再继续（PostToolUse 自动检查）。\n');
        process.exit(2);
      }
    }
    debug(`skip: python not found (${notFound && notFound.message})`);
    process.exit(0);
  } catch (error) {
    debug(`error: ${error && error.message}`);
    process.exit(0);
  }
});
