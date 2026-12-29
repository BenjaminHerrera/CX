"""Turn assistant output into messages that read well on a phone."""
import json
import math
import re
import time
import unicodedata

LIMIT = 1950  # Discord accepts 2,000 characters. Keep room for a reopened fence.
FENCE = re.compile(r'^( {0,3})(`{3,}|~{3,})\s*([^\s`]*)[^`]*$')
INLINE_CODE = 1500
LINK = re.compile(r'\[([^\]\n]+)\]\(\s*<?(https?://[^\s)>]+)>?(?:\s+(?:"[^"\n]*"|\'[^\'\n]*\'))?\s*\)', re.I)
EXTENSIONS = dict(python='py', javascript='js', typescript='ts', bash='sh', shell='sh', markdown='md', text='txt', console='txt', yaml='yml')


def unpaste(text):
    """Claude Code marks a collapsed paste with a tag. Keep what was written."""
    return re.sub(r'\n*<pasted_content id="([^"<>]{1,64})">\n(.*?)\n</pasted_content id="\1">\n*', r'\n\2\n', text, flags=re.S)


def automatic(text):
    """Claude Code saves commands, shell output and task reports like prompts. Nobody wrote them."""
    return bool(re.match(r'\s*<(?:command-(?:name|message|args)|local-command-[a-z]+|task-notification|bash-(?:input|stdout|stderr))>', text))


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in 'WF' else 0 if unicodedata.combining(c) else 1 for c in text)


def cells(line):
    parts = re.split(r'(?<!\\)\|', line.strip().removeprefix('|').removesuffix('|'))
    return [re.sub(r'\*\*|__|`', '', part.replace('\\|', '|')).strip() for part in parts]


def table(lines):
    """Discord shows no tables. Narrow ones align in a code block, wide ones become lists."""
    rows = [cells(line) for line in lines]
    head, body = rows[0], rows[2:]
    columns = len(head)
    body = [(row + [''] * columns)[:columns] for row in body]
    widths = [max(width(row[i]) for row in [head, *body]) for i in range(columns)]
    if sum(widths) + 2 * (columns - 1) <= 42:
        def draw(row):
            return '  '.join(cell + ' ' * (widths[i] - width(cell)) for i, cell in enumerate(row)).rstrip()
        return ['```', draw(head), '  '.join('─' * w for w in widths), *map(draw, body), '```']
    result = []
    for row in body:
        result.append('- **' + (row[0] or '–') + '**' + (': ' + row[1] if columns == 2 else ''))
        if columns > 2:
            result += [f'  - {head[i]}: {row[i]}' for i in range(1, columns) if row[i]]
    return result


def honest_link(match):
    """Show the target of a link whose text looks like another address."""
    label, target = match[1], match[2]
    looks = re.search(r'https?://|www\.|\b[a-z0-9-]+\.(?:com|org|net|io|dev|app|gov|edu|ai|co)\b', label, re.I)
    host = lambda value: re.sub(r'^https?://', '', value.strip('` ').lower()).split('/')[0].removeprefix('www.')
    return f'{label} (<{target}>)' if looks and host(label) != host(target) else match[0]


def convert(text):
    """Return Discord Markdown and the code blocks that are too long to show."""
    lines, output, files = text.replace('\r', '').split('\n'), [], []
    index = 0
    while index < len(lines):
        line = lines[index]
        fence = FENCE.match(line)
        if fence:
            end = index + 1
            while end < len(lines) and not re.fullmatch(r' {0,3}' + re.escape(fence[2][0]) + '{' + str(len(fence[2])) + r',}\s*', lines[end]):
                end += 1
            block, language = '\n'.join(lines[index + 1:end]), fence[3].lower()
            if len(block) > INLINE_CODE:
                extension = EXTENSIONS.get(language, language if re.fullmatch('[a-z0-9]{1,8}', language) else 'txt')
                name = f'code-{len(files) + 1}.{extension}'
                files.append((name, block.encode()))
                output.append(f'📎 `{name}` ({block.count(chr(10)) + 1} lines)')
            else:
                output += ['```' + language, *(part.replace('```', "'''") for part in lines[index + 1:end]), '```']
            index = end + 1
            continue
        if '|' in line and index + 1 < len(lines) and re.fullmatch(r'\s*\|?(?:\s*:?-+:?\s*\|)+(?:\s*:?-+:?\s*)?\|?\s*', lines[index + 1]):
            end = index + 2
            while end < len(lines) and '|' in lines[end] and lines[end].strip():
                end += 1
            output += table(lines[index:end])
            index = end
            continue
        heading = re.match(r'^ {0,3}(#{4,6})\s+(.*?)\s*#*$', line)
        if heading:
            line = '**' + heading[2].replace('**', '') + '**'
        elif re.fullmatch(r' {0,3}(?:-{3,}|\*{3,}|_{3,})\s*', line):
            line = ''
        # The container path of the project means nothing on a phone.
        line = re.sub(r'(?<![\w/.-])/workspace/main/(?=[\w.])', '', line)
        output.append(LINK.sub(honest_link, line))
        index += 1
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(output)).strip(), files


def with_files(content, texts):
    """A message with its text files, as one text for the assistant."""
    for name, body in texts:
        fence = '`' * max(3, *(len(run) + 1 for run in re.findall('`+', body)), 3)
        content += f'\n\nAttached file {json.dumps(name)}:\n{fence}\n{body}\n{fence}'
    return content.strip()


def split(text, limit=LIMIT):
    """Split at paragraphs, then lines, then words. Reopen a code block that was cut."""
    parts, fence = [], None
    while text:
        prefix = fence + '\n' if fence else ''
        room = limit - len(prefix) - 4
        if len(prefix) + len(text) <= limit:
            parts.append(prefix + text)
            break
        window = text[:room]
        cut = max(window.rfind('\n\n'), 0)
        if cut < room // 3:
            cut = max(window.rfind('\n'), 0)
        if cut < room // 3:
            cut = max(window.rfind(' '), 0)
        if cut < room // 3:
            cut = room
        chunk, text = text[:cut], text[cut:].lstrip('\n') if text[cut:cut + 1] == '\n' else text[cut:].lstrip(' ')
        for line in chunk.split('\n'):
            if line.startswith('```'):
                fence = None if fence else line
        parts.append(prefix + chunk.rstrip() + ('\n```' if fence else ''))
    return [part for part in parts if part.strip()]


def messages(text, most=5):
    """Return (parts, files). A very long reply is attached as one file instead."""
    body, files = convert(text)
    parts = split(body)
    if len(parts) > most:
        files = [('reply.md', text.encode())]
        parts = [split(body, 1500)[0] + '\n\n📎 The full reply is attached.']
    return parts, files


def slug(title):
    """The channel name for a title: lowercase words joined by dashes."""
    text = unicodedata.normalize('NFKC', title).lower().replace("'", '').replace('’', '')
    text = ''.join(c if c.isalnum() or unicodedata.category(c) in ('Mn', 'Mc', 'So') else '-' for c in text)
    return re.sub(r'-{2,}', '-', text).strip('-')[:90].strip('-') or 'conversation'


def title_from(name):
    """The conversation title for a channel that was renamed in Discord."""
    text = ' '.join(name.replace('-', ' ').replace('_', ' ').split())
    return (text[:1].upper() + text[1:])[:200]


def duration(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f'{seconds}s'
    if seconds < 3600:
        return f'{seconds // 60}m {seconds % 60:02}s'
    return f'{seconds // 3600}h {seconds % 3600 // 60:02}m'


def amount(count):
    """A number of tokens, short enough for a phone."""
    if count < 1000:
        return str(count)
    return f'{count / 1000:.0f}k' if count < 999500 else f'{count / 1000000:.1f}M'.replace('.0M', 'M')


def usage(context, limits):
    """One small gray line. Unknown parts are left out."""
    parts = []
    if context and context[0]:
        used, size = context
        parts.append(f'Context {amount(used)}' + (f' of {amount(size)} ({min(used / size, 1):.0%})' if size else ' tokens'))
    for name, percent, resets in limits or ():
        if resets and resets < time.time():
            continue  # It started again, and nobody has reported it since.
        left = math.floor(min(max(100 - percent, 0), 100))  # Never show more than there is.
        parts.append(('⚠️ ' if left <= 25 else '') + f'{name} {left}% left' + (
            f', resets <t:{int(resets)}:{"t" if resets - time.time() < 86400 else "f"}>' if resets else ''))
    return '-# 📊 ' + ' · '.join(parts) if parts else ''


def plain(text, limit):
    """One line without Markdown control characters, for titles and labels."""
    text = ' '.join(''.join(c for c in str(text) if c.isprintable() or c.isspace()).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def escape(text):
    return re.sub(r'([\\*_~`|>\[\]<#@])', r'\\\1', text)
