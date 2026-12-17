#!/usr/bin/env python3
"""Source-opted-in catalog core (stdlib only).

Pure source-backed eligibility: an offer folder is registered only when the
Keitaro offer metadata (exact local_path '/lander/<folder>/index.php' and
action_options.folder, unique identity) and bounded non-symlink on-disk
content signals agree. Offer names never select eligibility. See
docs/CATALOG.md.

Public API:
  generate_registry(offers, root, existing=None) -> dict
  refresh(offers, root, config_path, projection_path,
          registry_path=None, ledger_path=None) -> summary dict
"""
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_INDEX_BYTES = 2 * 1024 * 1024
CANONICAL_INCLUDE = '/opt/keitaro-vsl/current/include.php'
CANONICAL_INCLUDES = {
    '/opt/vsl-analytics/current/include.php',
    '/opt/vsl-analytics/include.php',
    CANONICAL_INCLUDE,
}
if os.environ.get('VSL_INCLUDE_PATH'):
    CANONICAL_INCLUDES.add(os.environ['VSL_INCLUDE_PATH'])
MAX_SCRIPT_BYTES = 1024 * 1024
MAX_SCRIPTS = 16
MAX_HLS_JS_TOKENS = 100000  # per source, fail closed before memory amplification
MAX_PATH_SEGMENTS = 8    # local dependency path length (web/js/bunny-player.js etc.)
IMPORT_DEPTH = 2         # levels of relative ES import following

LANDER_PREFIX = '/lander/'
# Same identifier class as the backend registry key regex (spaces, parens,
# dots allowed); traversal is blocked separately ('/' cannot appear).
FOLDER_RE = re.compile(r'^[A-Za-z0-9_ .()-]{1,255}$')
_GUID = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
# https only, player|iframe hosts, embed|play paths
EMBED_URL_RE = re.compile(
    r'https://(?:player|iframe)\.mediadelivery\.net/(?:embed|play)/(\d{1,10})/(' + _GUID + r')')
DATA_BUNNY_RE = re.compile(r'data-bunny-video\s*=\s*["\']?\s*(' + _GUID + r')', re.I)
DATA_BUNNY_LIBRARY_RE = re.compile(r'data-bunny-library\s*=\s*["\'](\d{3,8})["\']')
# actual supported Bunny URL constructor in local JS source: a quoted
# (single/double/backtick) https URL prefix - a bare domain mention or a
# comment never matches
BUNNY_URL_CONSTRUCTOR_RE = re.compile(
    r'["\'`]https://(?:player|iframe)\.mediadelivery\.net/(?:embed|play)/')
LIBRARY_ID_RE = re.compile(r'libraryId["\']?\s*[:=]\s*["\']?(\d{3,8})')
VIDEO_ID_RE = re.compile(r'videoId["\']?\s*[:=]\s*["\'](' + _GUID + r')')
WINDOW_BUNNY_RE = re.compile(r'window\.BUNNY\s*=')
BUNNY_HLS_HOST_RE = re.compile(r'vz-[a-z0-9]+(?:-[a-z0-9]+)*\.b-cdn\.net(?::443)?', re.I)
BUNNY_HLS_PATH_RE = re.compile(
    r'/(' + _GUID + r')/((?:[A-Za-z0-9_-]{1,64}/){0,2}[A-Za-z0-9_-]{1,64}\.m3u8)')
JS_TOKEN_RE = re.compile(
    r'''(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|'''
    r'(?P<regex>/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[\n])+/[A-Za-z]*)|'
    r'(?P<identifier>[A-Za-z_$][A-Za-z0-9_$]*)|(?P<punct>[^\s])', re.S)


def _bunny_hls_video(url):
    """Concrete HTTPS Bunny pull-zone URL only, never a substring match."""
    if not isinstance(url, str) or re.search(r'[\s\x00-\x1f\x7f]', url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != 'https' or not BUNNY_HLS_HOST_RE.fullmatch(parts.netloc):
        return None
    match = BUNNY_HLS_PATH_RE.fullmatch(parts.path)
    if not match or re.search(_GUID, match.group(2)):
        return None
    return match.group(1).lower()


class _HlsMarkup(HTMLParser):
    """Only actual media attributes, not links, JS strings or inert HTML."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.videos = set()
        self.media_ids = set()
        self.inline_scripts = []
        self.local_script_refs = []
        self.video_depth = 0
        self.inert = []
        self.script = None

    def handle_starttag(self, tag, attrs):
        if tag in ('template', 'textarea', 'style', 'xmp', 'noscript'):
            self.inert.append(tag)
        if self.inert:
            return
        attrs = dict(attrs)
        if tag == 'script':
            if (attrs.get('type') or '').lower() in ('', 'module', 'text/javascript', 'application/javascript'):
                if 'src' in attrs:
                    self.local_script_refs.append(attrs['src'])
                else:
                    self.script = []
            return
        if tag == 'video':
            self.video_depth += 1
        if tag == 'video' or (tag == 'source' and self.video_depth):
            if attrs.get('id'):
                self.media_ids.add(attrs['id'])
            for name in ('src', 'data-src'):
                guid = _bunny_hls_video(attrs.get(name))
                if guid:
                    self.videos.add(guid)

    def handle_endtag(self, tag):
        if self.inert:
            if tag == self.inert[-1]:
                self.inert.pop()
            return
        if tag == 'video':
            self.video_depth = max(0, self.video_depth - 1)
        if tag == 'script' and self.script is not None:
            self.inline_scripts.append(''.join(self.script))
            self.script = None

    def handle_data(self, data):
        if not self.inert and self.script is not None:
            self.script.append(data)


def _hls_tokens(text):
    """Opaque strings/regexes, bounded independently for each JS source."""
    tokens = []
    for match in JS_TOKEN_RE.finditer(_strip_js_comments(text)):
        if len(tokens) >= MAX_HLS_JS_TOKENS:
            return None
        value = match.group(0)
        if match.lastgroup == 'string':
            literal = value[1:-1]
            # Do not interpret escapes, interpolation or malformed JS.
            if '\\' in literal or '${' in literal or (value[0] != '`' and '\n' in literal):
                literal = None
            tokens.append(('string', literal))
        elif match.lastgroup == 'regex':
            tokens.append(('regex', None))
        else:
            tokens.append((match.lastgroup, value))
    return tokens


def _hls_js_videos(tokens, media_ids):
    """Bounded literal-use recognition, NOT a JS evaluator.

    A URL literal (or a single unmodified literal variable) must be used
    by loadSource, or src/setAttribute on a proven video/source binding.
    Strings containing sample code and computed/template URLs are inert.
    """
    values = [v if kind != 'string' else None for kind, v in tokens]
    writes = {}
    for i in range(len(tokens) - 1):
        if tokens[i][0] == 'identifier':
            following = values[i + 1:i + 3]
            if (values[i + 1] == '=' or
                    (len(following) == 2 and following[0] in ('+', '-', '*', '/', '%', '&', '|', '^', '<', '>', '?')
                     and following[1] in ('=', following[0]))):
                writes[values[i]] = writes.get(values[i], 0) + 1
    literals = {}
    media = set()
    for i in range(len(tokens) - 3):
        if (values[i] not in ('const', 'let', 'var') or
                tokens[i + 1][0] != 'identifier' or values[i + 2] != '='):
            continue
        name = values[i + 1]
        if writes.get(name) != 1:
            continue
        tail = values[i + 3:i + 9]
        if (tokens[i + 3][0] == 'string' and
                (i + 4 == len(tokens) or values[i + 4] in (';', ',', ')'))):
            literals[name] = tokens[i + 3][1]
        if (len(tail) == 6 and tail[0:2] == ['document', '.'] and
                tail[3] == '(' and tokens[i + 7][0] == 'string' and tail[5] == ')'):
            method, arg = tail[2], tokens[i + 7][1]
            if ((method == 'createElement' and arg in ('video', 'source')) or
                    (method == 'getElementById' and arg in media_ids) or
                    (method == 'querySelector' and (arg in ('video', 'source') or
                        (arg and arg.startswith('#') and arg[1:] in media_ids)))):
                media.add(name)

    def source_at(pos):
        if pos >= len(tokens):
            return None
        kind, value = tokens[pos]
        return _bunny_hls_video(value if kind == 'string' else literals.get(value))

    found = set()
    for i in range(len(tokens) - 4):
        if tokens[i][0] != 'identifier' or values[i + 1] != '.':
            continue
        source = None
        if values[i + 2:i + 4] == ['loadSource', '('] and values[i + 5:i + 6] == [')']:
            source = source_at(i + 4)
        elif values[i] in media:
            if values[i + 2:i + 4] == ['src', '=']:
                if i + 5 == len(tokens) or values[i + 5] in (';', ',', ')', '}'):
                    source = source_at(i + 4)
            elif (values[i + 2:i + 4] == ['setAttribute', '('] and
                  tokens[i + 4] in (('string', 'src'), ('string', 'data-src')) and
                  values[i + 5:i + 6] == [','] and values[i + 7:i + 8] == [')']):
                source = source_at(i + 6)
        if source:
            found.add(source)
    return found


def _hls_videos(index_text, local_scripts):
    markup = _HlsMarkup()
    markup.feed(index_text)
    markup.close()
    found = set(markup.videos)
    # The general collector is intentionally unchanged. HLS follows only
    # live script tags/import tokens, never its regex-only sample matches.
    pending = [(source, pathlib.Path('.'), 0) for source in markup.inline_scripts]
    seen = set()

    def add_script(ref, parent, depth):
        rel = _safe_rel(str(parent / ref)) if isinstance(ref, str) else None
        key = str(rel) if rel is not None else None
        if key in local_scripts and key not in seen:
            seen.add(key)
            pending.append((local_scripts[key], rel.parent, depth))

    for ref in markup.local_script_refs:
        # Validate before joining: an absolute/schemed ref must not
        # become a relative path through pathlib normalization.
        rel = _safe_rel(ref)
        if rel is not None:
            add_script(str(rel), pathlib.Path('.'), 1)
    while pending:
        source, parent, depth = pending.pop(0)
        tokens = _hls_tokens(source)
        if tokens is None:
            continue
        found.update(_hls_js_videos(tokens, markup.media_ids))
        if depth < IMPORT_DEPTH:
            for i in range(len(tokens) - 1):
                if tokens[i] in (('identifier', 'from'), ('identifier', 'import')):
                    kind, ref = tokens[i + 1]
                    if kind == 'string' and ref and ref.endswith('.js') and _safe_rel(ref) is not None:
                        add_script(ref, parent, depth + 1)
    return found


def _strip_html_comments(text):
    """Blank out <!-- ... --> HTML comments (newlines preserved) so
    disabled/commented markup never produces an eligibility signal."""
    out = []
    i, n = 0, len(text)
    while i < n:
        j = text.find('<!--', i)
        if j == -1:
            out.append(text[i:])
            break
        out.append(text[i:j])
        k = text.find('-->', j + 4)
        end = n if k == -1 else k + 3
        out.append('\n' * text.count('\n', j, end))
        i = end
    return ''.join(out)


def _strip_js_comments(text):
    """Blank out JS line/block comments while PRESERVING string literals
    (a // inside a "https://..." string never starts a comment because the
    whole string is consumed atomically first). Newlines are preserved so
    regexes keep line structure. An unterminated quote is treated as a
    literal character and scanning continues."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '/' and i + 1 < n and text[i + 1] == '/':
            k = text.find('\n', i)
            i = n if k == -1 else k
            continue
        if c == '/' and i + 1 < n and text[i + 1] == '*':
            k = text.find('*/', i + 2)
            end = n if k == -1 else k + 2
            out.append('\n' * text.count('\n', i, end))
            i = end
            continue
        if c in ('"', "'", '`'):
            j = i + 1
            while j < n:
                if text[j] == '\\':
                    j += 2
                    continue
                if text[j] == c:
                    break
                j += 1
            if j < n:
                out.append(text[i:j + 1])
                i = j + 1
            else:
                out.append(c)
                i += 1
            continue
        out.append(c)
        i += 1
    return ''.join(out)
SCRIPT_SRC_RE = re.compile(r'<script[^>]+src\s*=\s*["\']([^"\']+)["\']', re.I)
SCRIPT_BLOCK_RE = re.compile(r'(<script\b[^>]*>)(.*?)(</script\s*>)',
                             re.I | re.S)
ES_IMPORT_RE = re.compile(r'(?:from|import)\s+["\']([^"\']+\.js)["\']')

_PHP_USER = os.environ.get('VSL_PHP_USER', 'keitaro')
REGISTRY_MODE = 0o640


def _normalize_roots(root):
    if isinstance(root, (list, tuple)):
        return [pathlib.Path(r) for r in root]
    return [pathlib.Path(root)]


def _safe_rel(rel):
    """Bounded local dependency: relative, no traversal, no api.php, path
    length up to MAX_PATH_SEGMENTS segments (import depth is tracked
    separately by the caller)."""
    if not isinstance(rel, str) or not rel:
        return None
    rel = rel.split('#', 1)[0].split('?', 1)[0]   # strip ?v=5 query / fragment
    if not rel or '://' in rel or rel.startswith('//') or rel.startswith('/'):
        return None
    if 'api.php' in rel.lower():
        return None
    parts = pathlib.PurePosixPath(rel).parts
    if not parts or len(parts) > MAX_PATH_SEGMENTS or '..' in parts or '.' in parts:
        return None
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', p) for p in parts):
        return None
    return pathlib.Path(*parts)


def _nonsymlink_dir(path):
    """Every component from filesystem root down to path is a non-symlink
    directory (root and parent folders included, leaf not exempt)."""
    p = pathlib.Path(os.path.abspath(str(path)))
    cur = pathlib.Path(p.anchor) if p.anchor else pathlib.Path('.')
    parts = p.parts[1:] if p.anchor else p.parts
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return False
    return True


def _read_bounded(path, limit):
    """Regular non-symlink bounded read via a no-follow descriptor: the
    leaf cannot be swapped to a symlink, fstat re-checks the type/size
    after open, and the read is hard-bounded to limit+1 bytes so a
    concurrently growing file can never exceed the budget. Parents are
    not followed here: callers must pass a path whose parent chain was
    already verified."""
    try:
        # O_NONBLOCK: a FIFO (or device) leaf would otherwise block the
        # open indefinitely; the fstat below rejects it because it is not
        # a regular file. O_NONBLOCK is a no-op for regular files.
        fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
                     | getattr(os, 'O_NONBLOCK', 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if st.st_size > limit:
            return None
        data = b''
        while len(data) <= limit:
            chunk = os.read(fd, min(65536, limit + 1 - len(data)))
            if not chunk:
                break
            data += chunk
        if len(data) > limit:
            return None
        return data.decode('utf-8', errors='replace')
    except OSError:
        return None
    finally:
        os.close(fd)


def _read_prefix(path, n=512):
    """First n bytes of a regular file. No size rejection: large indexes
    are still prefix-checkable (new-clone detection). Every directory
    component of the parent chain is validated non-symlink BEFORE any
    byte is read (no reads outside the allowed real tree), and the leaf
    is opened with O_NOFOLLOW + fstat so it cannot be raced to a link."""
    path = pathlib.Path(path)
    if not _nonsymlink_dir(path.parent):
        return None
    try:
        # O_NONBLOCK: a FIFO index would block the open indefinitely;
        # fstat rejects non-regular leaves right after. No-op for regular
        # files.
        fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
                     | getattr(os, 'O_NONBLOCK', 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, n)
    except OSError:
        return None
    finally:
        os.close(fd)


def _collect_local_scripts(index_path, index_text):
    """Local scripts referenced by the index (script src, incl. module
    scripts) plus relative ES module imports (IMPORT_DEPTH levels),
    non-symlink parent chains, no api.php, bounded."""
    base = index_path.parent
    found = {}
    frontier = []
    for rel in SCRIPT_SRC_RE.findall(index_text):
        p = _safe_rel(rel)
        if p is not None:
            frontier.append((p, 1))
    for rel in ES_IMPORT_RE.findall(index_text):
        p = _safe_rel(rel)
        if p is not None:
            frontier.append((p, 1))
    seen = set()
    while frontier and len(found) < MAX_SCRIPTS:
        rel, depth = frontier.pop(0)
        if rel in seen:
            continue
        seen.add(rel)
        target = base / rel
        # every parent directory of the dependency must be a non-symlink dir
        parent_parts = list(rel.parts[:-1])
        if parent_parts and not _nonsymlink_dir(base / pathlib.Path(*parent_parts)):
            continue
        text = _read_bounded(target, MAX_SCRIPT_BYTES)
        if text is None:
            continue
        found[str(rel)] = text
        if depth < IMPORT_DEPTH:
            for sub in ES_IMPORT_RE.findall(text):
                p = _safe_rel(str(pathlib.PurePosixPath(str(rel)).parent / sub))
                if p is not None:
                    frontier.append((p, depth + 1))
    return found


def _strip_inline_script_comments(html):
    """Blank JS comments inside INLINE <script> bodies (no src attr) so a
    quoted disabled iframe/const line inside an inline script never
    produces an eligibility signal. External local script files are
    handled by _strip_js_comments at read time."""
    def repl(m):
        open_tag, body, close = m.group(1), m.group(2), m.group(3)
        if re.search(r'\bsrc\s*=', open_tag, re.I):
            return m.group(0)
        return open_tag + _strip_js_comments(body) + close
    return SCRIPT_BLOCK_RE.sub(repl, html)


def _find_index(roots, folder):
    """Locate a safe bounded index; never read a link, FIFO or parent escape."""
    if (not isinstance(folder, str) or not FOLDER_RE.fullmatch(folder)
            or folder in ('.', '..')):
        return None, 'unsafe_folder'
    index_path = None
    for r in roots:
        rpath = pathlib.Path(r)
        if not _nonsymlink_dir(rpath):
            continue          # root itself (or a parent) is a symlink: skip
        fdir = rpath / folder
        try:
            dst = os.lstat(fdir)
        except OSError:
            continue
        if stat.S_ISLNK(dst.st_mode):
            return None, 'symlink_parent'
        if not stat.S_ISDIR(dst.st_mode):
            continue
        cand = fdir / 'index.php'
        try:
            st = os.lstat(cand)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode):
            return None, 'symlink_index'
        if not stat.S_ISREG(st.st_mode):
            return None, 'index_not_regular'
        if st.st_size > MAX_INDEX_BYTES:
            return None, 'index_too_large'
        index_path = cand
        break
    if index_path is None:
        return None, 'index_missing'
    return index_path, None


def _literal_include_operand(tokens):
    """A complete literal include operand, excluding static method samples."""
    for start, token in enumerate(tokens):
        if token[0] != 'word' or token[1] not in ('include', 'include_once', 'require', 'require_once'):
            continue
        if start >= 2 and tokens[start - 2:start] == [('punct', ':'), ('punct', ':')]:
            continue
        if start and tokens[start - 1] not in (('punct', '@'), ('punct', '{'), ('punct', '}'), ('punct', ')'), ('punct', ':'), ('punct', '=')):
            continue
        operand = tokens[start + 1:]
        if len(operand) == 1 and operand[0][0] == 'string' and operand[0][1] in CANONICAL_INCLUDES:
            return True
        if (len(operand) == 3 and operand[0] == ('punct', '(') and operand[2] == ('punct', ')')
                and operand[1][0] == 'string' and operand[1][1] in CANONICAL_INCLUDES):
            return True
    return False


def has_canonical_include(text):
    """Recognize literal include/require PHP syntax, excluding inert samples.

    This is a lexical opt-in check, not PHP execution. Strings, comments,
    heredocs and HTML comments cannot donate an include token. Computed paths
    are deliberately unsupported; operators use the canonical literal line.
    """
    text = _strip_html_comments(text)
    opener = re.compile(r'<\?php\s', re.I)
    heredoc = re.compile(r'<<<[ \t]*[\'"]?([A-Za-z_][A-Za-z0-9_]*)[\'"]?[ \t]*\r?\n')
    tokens = []
    in_php = False
    i = 0
    while i < len(text):
        if not in_php:
            match = opener.search(text, i)
            if not match:
                break
            i = match.end()
            in_php = True
            tokens = []
            continue
        if text.startswith('?>', i):
            if _literal_include_operand(tokens):
                return True
            in_php = False
            i += 2
            tokens = []
            continue
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if text.startswith('/*', i):
            end = text.find('*/', i + 2)
            if end < 0:
                break
            i = end + 2
            continue
        if text.startswith('//', i) or c == '#':
            end = text.find('\n', i)
            close = text.find('?>', i)
            if close >= 0 and (end < 0 or close < end):
                i = close
            else:
                i = len(text) if end < 0 else end + 1
            continue
        if text.startswith('<<<', i):
            match = heredoc.match(text, i)
            if not match:
                return False
            end = re.compile(r'(?m)^[ \t]*' + re.escape(match.group(1)) + r'(?=;|[,\)\]\r\n]|$)').search(text, match.end())
            if end is None:
                return False
            i = end.end()
            tokens.append(('opaque', None))
            continue
        if c in ('\'', '"', '`'):
            end = i + 1
            while end < len(text):
                if text[end] == '\\':
                    end += 2
                    continue
                if text[end] == c:
                    break
                end += 1
            if end >= len(text):
                break
            value = text[i + 1:end]
            tokens.append(('string', value if '\\' not in value and c != '`' else None))
            i = end + 1
        elif c.isalpha() or c == '_':
            end = i + 1
            while end < len(text) and (text[end].isalnum() or text[end] == '_'):
                end += 1
            tokens.append(('word', text[i:end].lower()))
            i = end
        else:
            tokens.append(('punct', c))
            i += 1
        # Only a short literal include operand and its immediate context can
        # opt in. Keep a rolling window even for a 2MB PHP statement.
        if len(tokens) > 16:
            tokens = tokens[-16:]
        if tokens and tokens[-1] == ('punct', ';'):
            # Match an entire path operand, never a concatenated sample path.
            if _literal_include_operand(tokens[:-1]):
                return True
            tokens = []
    return False


def scan_folder(roots, folder):
    """Canonical include opts in; video classification is informational."""
    index_path, reason = _find_index(roots, folder)
    if index_path is None:
        return None, reason
    text = _read_bounded(index_path, MAX_INDEX_BYTES)
    if text is None:
        return None, 'index_unreadable'
    if not has_canonical_include(text):
        return None, 'no_canonical_include'
    try:
        signal, video = _classify_source(index_path, text)
    except (ValueError, AssertionError, RecursionError):
        # Informational markup/JS parsing never decides consent or identity.
        signal, video = None, None
    return (signal, video) if signal else ('native_or_dynamic', '')


class FolderInventory:
    """Stat every candidate, read source only after its identity/stamp changes.

    Index content never leaves this root-only process. Bounded entries track
    the current metadata candidates, not an unbounded history of folder names.
    Safety validation is repeated even when the source classification is cached.
    """
    def __init__(self):
        self.entries = {}

    def inspect(self, roots, folder, force=False):
        path, reason = _find_index(roots, folder)
        if path is None:
            self.entries.pop(folder, None)
            return None, reason
        try:
            st = os.lstat(path)
            dst = os.lstat(path.parent)
        except OSError:
            self.entries.pop(folder, None)
            return None, 'index_missing'
        stamp = (str(path), dst.st_dev, dst.st_ino, st.st_dev, st.st_ino,
                 st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        previous = self.entries.get(folder)
        if not force and previous and previous[0] == stamp:
            return previous[1]
        result = scan_folder(roots, folder)
        self.entries[folder] = (stamp, result)
        return result

    def retain(self, folders):
        for folder in set(self.entries) - set(folders):
            del self.entries[folder]


def _classify_source(index_path, text):
    # eligibility is decided on live code only: HTML comments in the
    # index, JS comments in inline <script> bodies and JS comments in
    # local script files are blanked out (string literals preserved)
    code_text = _strip_inline_script_comments(_strip_html_comments(text))

    scripts = _collect_local_scripts(index_path, code_text)
    script_text = '\n'.join(_strip_js_comments(v) for v in scripts.values())
    hls_videos = _hls_videos(code_text, scripts)

    # 1. static: concrete https Bunny embed/play URL in the index (iframe
    #    src or data-src, including rendered JS constants).
    urls = set(EMBED_URL_RE.findall(code_text))
    if len(urls) > 1:
        return None, 'multiple_bunny_frames'
    # Direct HLS must not hide a second concrete Bunny identity behind
    # an earlier iframe/custom return. Existing iframe branch priority
    # stays unchanged when all live signals agree on the same video.
    if hls_videos:
        all_videos = hls_videos | {
            guid.lower() for _, guid in EMBED_URL_RE.findall(code_text + '\n' + script_text)}
        if BUNNY_URL_CONSTRUCTOR_RE.search(script_text):
            if WINDOW_BUNNY_RE.search(code_text) and LIBRARY_ID_RE.search(code_text):
                all_videos.update(g.lower() for g in VIDEO_ID_RE.findall(code_text))
            if LIBRARY_ID_RE.search(script_text) or DATA_BUNNY_LIBRARY_RE.search(code_text):
                all_videos.update(g.lower() for g in DATA_BUNNY_RE.findall(code_text))
        if len(all_videos) > 1:
            return None, 'multiple_bunny_sources'
    if len(urls) == 1:
        return 'static_bunny_iframe', urls.pop()[1]

    # conflicting local-JS video sources are computed BEFORE the custom
    # branch so a custom player cannot bypass ambiguity rejection
    js_urls = set(EMBED_URL_RE.findall(script_text))
    if len(js_urls) > 1:
        return None, 'multiple_bunny_sources'

    # 2. custom player: window.BUNNY config with concrete videoId (+ real
    #    libraryId) and a local bunny-playback.js whose SOURCE actually
    #    constructs a supported https Bunny URL (quoted constructor in
    #    live code), not a bare domain mention or a commented-out line.
    if (WINDOW_BUNNY_RE.search(code_text)
            and VIDEO_ID_RE.search(code_text)
            and LIBRARY_ID_RE.search(code_text)
            and BUNNY_URL_CONSTRUCTOR_RE.search(script_text)
            and ('bunny-playback' in code_text
                 or any('bunny-playback' in k for k in scripts))):
        return 'custom_bunny_playback', VIDEO_ID_RE.search(code_text).group(1)

    # 3. dynamic embed: data-bunny-video GUID in the index plus local JS
    #    (script src or module import, nested paths allowed) with a real
    #    libraryId and a Bunny embed URL (template or concrete).
    if len(js_urls) == 1:
        return 'dynamic_bunny_embed', js_urls.pop()[1]
    m_guid = DATA_BUNNY_RE.search(code_text)
    m_lib = (LIBRARY_ID_RE.search(script_text)
             or DATA_BUNNY_LIBRARY_RE.search(code_text))
    if m_guid and m_lib and BUNNY_URL_CONSTRUCTOR_RE.search(script_text):
        return 'dynamic_bunny_embed', m_guid.group(1)

    # 4. Concrete direct Bunny HLS used by native video or Hls.js. This
    # only makes a folder eligible; it does NOT attribute browser blobs.
    if hls_videos:
        return 'direct_bunny_hls', next(iter(hls_videos))

    # Other native/HLS players remain visibly excluded.
    if '.m3u8' in code_text or 'application/vnd.apple.mpegurl' in code_text:
        return None, 'native_or_hls'
    return None, 'no_bunny_signal'


def _identity_matches(offer, folder):
    """Exact Keitaro local_path contract: '/lander/<folder>/index.php'."""
    lp = offer.get('local_path')
    if not isinstance(lp, str):
        return False
    return lp == '%s%s/index.php' % (LANDER_PREFIX, folder)


def _build_entry(offer, signal, video, prev):
    oid = offer.get('id')
    oname = str(offer.get('name') or '')
    entry = dict(prev) if isinstance(prev, dict) else {}
    entry.update({
        'name': '%s · %s' % (oid, oname),
        'offer_id': oid,
        'offer_name': oname,
        'selector': 'auto-bunny',
        'formSelector': 'form',
        'activationSelector': '',
        'discovery': True,
        'video': video,
        'signal': signal,
    })
    entry.setdefault('duration', 0)
    entry.setdefault('nativeMedia', True)
    return entry


def generate_registry(offers, root, existing=None, inspectable=None, inventory=None):
    """Pure resolver. Never touches the network or writes files.

    offers: list of Keitaro offer dicts - the FULL successful active-local
    metadata snapshot: identity uniqueness is always computed against ALL
    of it, never against a disk-filtered subset (a folder sharing its KT
    ID with any other folder in the snapshot stays ambiguous even when
    only one of them carries the include line).
    root:   lander root path (PathLike/str or list of roots).
    existing: previous registry map (folder -> entry) to preserve.
    inspectable: optional set of folders allowed for disk content scans
    (the CLI prefix filter); None scans every candidate folder. Metadata
    resolution (uniqueness, deletion, identity) is NEVER filtered by it.

    Returns {'registered': {folder: entry}, 'unattributed': {folder: reason},
    'excluded': {key: reason}}. Ambiguous, deleted, drifted or unsafe
    identities are unattributed, never guessed.
    """
    roots = _normalize_roots(root)
    existing = existing if isinstance(existing, dict) else {}
    registered = {}
    unattributed = {}
    excluded = {}
    by_folder = {}
    id_folders = {}

    for o in offers:
        if not isinstance(o, dict):
            continue
        ao = o.get('action_options')
        folder = ao.get('folder') if isinstance(ao, dict) else None
        if o.get('offer_type') != 'local':
            key = folder or str(o.get('id'))
            excluded[key] = 'not_local'
            continue
        if not folder and not o.get('local_path'):
            excluded[str(o.get('id'))] = 'not_local'
            continue
        if o.get('state') == 'deleted':
            if folder:
                unattributed[folder] = 'deleted_offer'
            else:
                excluded[str(o.get('id'))] = 'deleted_offer'
            continue
        if o.get('state') != 'active':
            key = folder or str(o.get('id'))
            excluded[key] = 'inactive_state'
            continue
        if not folder:
            excluded[str(o.get('id'))] = 'no_folder'
            continue
        oid = o.get('id')
        if type(oid) is not int or oid <= 0:
            excluded[folder] = 'invalid_offer_id'
            continue
        by_folder.setdefault(folder, []).append(o)
        id_folders.setdefault(oid, []).append(folder)

    for folder in sorted(set(by_folder) | set(existing)):
        if folder not in by_folder:
            # FAIL CLOSED (TG3859): a folder absent from a successful API
            # fetch (deleted, revoked, inactive or renamed) is REMOVED -
            # its PHP tokens must stop being accepted immediately. The
            # identity ledger still blocks reuse of its KT ID. Transient
            # API failures are handled earlier: the CLI never calls
            # refresh without a successful full fetch.
            unattributed[folder] = 'source_absent'
            continue
        offers_f = by_folder[folder]
        if len(offers_f) > 1 or len(id_folders.get(offers_f[0]['id'], [])) > 1:
            unattributed[folder] = 'ambiguous_identity'
            continue
        offer = offers_f[0]
        if (not isinstance(folder, str) or not FOLDER_RE.fullmatch(folder)
                or folder in ('.', '..')):
            unattributed[folder] = 'unsafe_folder'
            continue
        if not _identity_matches(offer, folder):
            unattributed[folder] = 'identity_mismatch'
            continue
        if inspectable is not None and folder not in inspectable:
            # not instrumented (no include line, not registered): metadata
            # was still fully resolved above; no disk scan, no row
            continue
        signal, video = (inventory.inspect(roots, folder) if inventory is not None
                         else scan_folder(roots, folder))
        if signal is None:
            unattributed[folder] = video
            continue
        registered[folder] = _build_entry(offer, signal, video, existing.get(folder))

    if inventory is not None:
        inventory.retain(by_folder)
    return {'registered': registered, 'unattributed': unattributed, 'excluded': excluded}


def load_json(path):
    p = pathlib.Path(path)
    return json.loads(p.read_text(encoding='utf-8'))


def _apply_ledger(result, ledger):
    """No-reuse identity ledger: a folder can never silently switch KT ID,
    and an ID can never be reused for a different folder. Conflicts fail
    closed (entry moves to unattributed)."""
    f2i = ledger.setdefault('folder_to_id', {})
    i2f = ledger.setdefault('id_to_folder', {})
    if not isinstance(f2i, dict) or not isinstance(i2f, dict):
        raise ValueError('corrupt identity ledger')
    for folder in list(result['registered']):
        entry = result['registered'][folder]
        oid = entry.get('offer_id')
        if not isinstance(oid, int):
            continue
        old_folder = i2f.get(str(oid))
        old_id = f2i.get(folder)
        if (old_id is not None and old_id != oid) or (old_folder is not None and old_folder != folder):
            result['unattributed'][folder] = 'identity_conflict'
            del result['registered'][folder]
            continue
        f2i[folder] = oid
        i2f[str(oid)] = folder


def _seed_ledger(ledger, existing):
    """First run: adopt the bindings already published in the config
    registry so historical identities are never reused."""
    f2i = ledger.setdefault('folder_to_id', {})
    i2f = ledger.setdefault('id_to_folder', {})
    if f2i or i2f:
        return ledger
    for f, e in existing.items():
        if not isinstance(e, dict):
            continue
        oid = e.get('offer_id')
        if isinstance(oid, int) and oid > 0 and isinstance(f, str):
            f2i[f] = oid
            i2f[str(oid)] = f
    return ledger


def _fsync_dir(p):
    if not hasattr(os, 'O_DIRECTORY'):
        return
    try:
        dfd = os.open(str(p), os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _prepare_json(path, obj, mode=0o600, php_acl=False,
                  keep_mode=False, keep_owner=False, group_gid=None):
    """Prepare one durable temp publication WITHOUT making it visible.

    Everything that can fail happens here: write, fsync, fchmod, chown,
    PHP ACL. fchmod applies the intended mode regardless of the daemon
    umask (UMask=0077 must not turn 0640 into 0600). Ownership changes
    run only as root. Returns the temp path; the caller publishes with
    _publish_json. On any error the temp is removed and NO reader-visible
    file has been touched.

    - keep_mode/keep_owner: preserve the existing file mode and uid/gid
      (main config stays root:keitaro-vsl 0640, secrets intact).
    - group_gid: registry gets root:<group of the config> and 0640 so the
      backend can read it.
    - php_acl: client projection gets u:keitaro:r-- applied to the temp
      file BEFORE publication with check=True; ACL errors are fatal,
      never ignored (root only).
    """
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    is_root = getattr(os, 'geteuid', lambda: -1)() == 0
    if keep_mode:
        try:
            mode = stat.S_IMODE(os.lstat(p).st_mode)
        except OSError:
            pass
    uid = gid = None
    if keep_owner:
        try:
            st = os.lstat(p)
            uid, gid = st.st_uid, st.st_gid
        except OSError:
            pass
    elif is_root:
        uid = 0
        gid = group_gid if group_gid is not None else 0
    tmp = p.with_name('%s.tmp-%d' % (p.name, os.getpid()))
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        try:
            if hasattr(os, 'fchmod'):
                os.fchmod(fd, mode)   # exact mode, immune to the daemon umask
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                fd = None
                json.dump(obj, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
        finally:
            if fd is not None:
                os.close(fd)
        if is_root and uid is not None and hasattr(os, 'chown'):
            os.chown(tmp, uid, gid)
        if php_acl and is_root:
            if not shutil.which('setfacl'):
                raise RuntimeError('setfacl unavailable for PHP projection ACL')
            # ACL on the temp before publication; failures are fatal
            subprocess.run(['setfacl', '-m', 'u:%s:r--' % _PHP_USER, str(tmp)],
                           check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return tmp
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _publish_json(tmp, path):
    """Atomically make a prepared temp visible; nothing here can partially
    fail (single rename + directory fsync)."""
    p = pathlib.Path(path)
    os.replace(tmp, p)
    _fsync_dir(p.parent)


def refresh(offers, root, config_path, projection_path,
            registry_path=None, ledger_path=None, inspectable=None, inventory=None,
            skip_unchanged=False):
    """One synchronization step with explicit crash ordering.

    Phase 1 (no writes at all): full metadata resolution, ledger checks.
    Phase 2: the identity ledger is made durable FIRST (it is internal to
    the synchronizer and must never lag behind a published generation).
    Phase 3: ALL reader-visible publications are fully prepared (write +
    fsync + fchmod + chown + ACL) BEFORE any of them becomes visible; a
    preparation failure leaves every previous file intact (consistent old
    generation, nothing half-published).
    Phase 4 publication order (fail-closed crash semantics):
      1. backend registry   - revocation first: the collector stops
         accepting events for removed folders even if we crash here;
      2. PHP projection     - token minting for removed folders stops;
      3. main config        - updated only when the registry changed,
         mode/uid/gid and all other keys (secrets, auth, db,
         registry_path) preserved; deployment is the only writer of
         registry_path.
    A crash between steps leaves the stricter (revoked) side ahead, never
    the weaker one; the next tick re-converges.
    """
    roots = _normalize_roots(root)
    if not any(os.path.isdir(r) for r in roots):
        raise FileNotFoundError('lander root not found: %s' % (root,))

    cfg = load_json(config_path)
    if not isinstance(cfg, dict):
        raise ValueError('config is not an object: %s' % config_path)
    existing = cfg.get('registry')
    if not isinstance(existing, dict):
        existing = {}

    result = generate_registry(offers, roots, existing=existing,
                               inspectable=inspectable, inventory=inventory)

    ledger = None
    ledger_before = None
    if ledger_path:
        try:
            ledger = load_json(ledger_path)
        except FileNotFoundError:
            ledger = {}
        if not isinstance(ledger, dict):
            raise ValueError('identity ledger is not an object: %s' % ledger_path)
        ledger_before = {key: dict(value) if isinstance(value, dict) else value
                         for key, value in ledger.items()}
        ledger = _seed_ledger(ledger, existing)
        _apply_ledger(result, ledger)

    # Phase 2: ledger durable first (internal, never reader-visible).
    ledger_tmp = None
    if ledger is not None and (not skip_unchanged or ledger != ledger_before):
        ledger_tmp = _prepare_json(ledger_path, ledger, mode=0o600)
        _publish_json(ledger_tmp, ledger_path)

    projection_obj = {'token_secret': cfg.get('token_secret'),
                      'registry': result['registered']}
    if skip_unchanged and result['registered'] == existing:
        try:
            identical = load_json(projection_path) == projection_obj
            if registry_path:
                identical = identical and load_json(registry_path) == result['registered']
        except (OSError, ValueError):
            identical = False
        if identical:
            return {'registered': len(result['registered']),
                    'unattributed': len(result['unattributed']),
                    'excluded': len(result['excluded'])}

    # Phase 3: prepare every reader-visible publication completely before
    # any rename. Any failure here (ACL, disk, permissions) leaves all
    # previous files untouched.
    prepared = []
    try:
        registry_gid = None
        if registry_path:
            try:
                registry_gid = os.stat(config_path).st_gid
            except OSError:
                registry_gid = None
            prepared.append(('registry', registry_path,
                             _prepare_json(registry_path, result['registered'],
                                           mode=REGISTRY_MODE,
                                           group_gid=registry_gid)))
        prepared.append(('projection', projection_path,
                         _prepare_json(projection_path, projection_obj,
                                       mode=0o600, php_acl=True)))
        config_tmp = None
        if result['registered'] != existing:
            cfg['registry'] = result['registered']
            config_tmp = _prepare_json(config_path, cfg,
                                       keep_mode=True, keep_owner=True)
            prepared.append(('config', config_path, config_tmp))
        # Phase 4: publish, backend revocation first.
        for name, path, tmp in prepared:
            _publish_json(tmp, path)
    finally:
        for _name, _path, tmp in prepared:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    return {'registered': len(result['registered']),
            'unattributed': len(result['unattributed']),
            'excluded': len(result['excluded'])}
