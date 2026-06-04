#!/usr/bin/env python3
import re

def is_combining_mark(c):
    cp = ord(c)
    return (0x0300 <= cp <= 0x036F or
            0x1AB0 <= cp <= 0x1AFF or
            0x1DC0 <= cp <= 0x1DFF or
            0x20D0 <= cp <= 0x20FF or
            0xFE20 <= cp <= 0xFE2F)

def is_razryadka_space(c):
    return c in (' ', '\t', '\u00A0', '\u202F')

def read_letter_cluster(chars, start):
    if start >= len(chars):
        return None
    first = chars[start]
    if not first.isalpha():
        return None
    s = first
    i = start + 1
    while i < len(chars) and is_combining_mark(chars[i]):
        s += chars[i]
        i += 1
    return (s, i)

class RazryadkaParsed:
    def __init__(self, text, end):
        self.text = text
        self.end = end

def parse_razryadka_phrase(chars, start):
    res = read_letter_cluster(chars, start)
    if not res:
        return None
    first, i = res
    # Razryadka phrase can only start at the beginning of a "word" (after space/punct or start).
    # If previous char is alphabetic, this is mid-word (e.g. last letter of normal word + space + next),
    # reject to avoid chaining last-letter into following razryadka or connector.
    if start > 0 and chars[start-1].isalpha():
        return None
    words = []
    current = first
    single_sep_count = 0
    word_break_count = 0
    total_letters = 1
    max_word_letters = 1
    current_word_letters = 1

    while True:
        sep_start = i
        while i < len(chars) and is_razryadka_space(chars[i]):
            i += 1
        sep_len = i - sep_start
        if sep_len == 0:
            break
        res2 = read_letter_cluster(chars, i)
        if not res2:
            i = sep_start
            break
        next_letter, next_i = res2
        if sep_len == 1:
            # Only append if this appears to be a single-letter cluster (as in razryadka),
            # i.e. the char immediately after this cluster is NOT alphabetic (would mean
            # start of a normal multi-letter word, in which case we stop the raz phrase
            # before including its first letter, to avoid gluing e.g. first letter of
            # following word after raz, or in connector+raz cases).
            is_start_of_longer_word = next_i < len(chars) and chars[next_i].isalpha()
            if is_start_of_longer_word:
                i = sep_start
                break
            current += next_letter
            current_word_letters += 1
            total_letters += 1
            single_sep_count += 1
            max_word_letters = max(max_word_letters, current_word_letters)
        else:
            words.append(current)
            current = next_letter
            current_word_letters = 1
            total_letters += 1
            word_break_count += 1
        i = next_i

    max_word_letters = max(max_word_letters, current_word_letters)
    words.append(current)

    if single_sep_count < 2:
        return None

    # Avoid gluing common single-letter words ("и", "о", "в", "к" etc.) into a following
    # razryadka phrase. E.g. "и о зарытыхъ" (with raz on "зарытыхъ"), "литературой о морскихъ",
    # "Прекрасенъ и самый" etc. would otherwise become "иозарытыхъ", "литературойоморскихъ",
    # "Прекрасенъисамый" because the detector chains across the normal space.
    # Real razryadka that happens to start with such letter will instead get its first letter
    # left separated (e.g. "и стина" instead of "истина"), which is a lesser evil than
    # incorrect word gluing.
    start_lower = first.lower()
    if len(start_lower) == 1 and start_lower in 'ио':
        return None

    if max_word_letters < 4 and not (word_break_count > 0 and total_letters >= 5):
        return None

    return RazryadkaParsed(' '.join(words), i)

def derazryadka_text(input_str):
    chars = list(input_str)
    out = []
    i = 0
    while i < len(chars):
        parsed = parse_razryadka_phrase(chars, i)
        if parsed:
            out.append(parsed.text)
            i = parsed.end
        else:
            out.append(chars[i])
            i += 1
    body = ''.join(out)
    # Glue first letter repair (as in derazryadka.rs)
    # Use explicit ws to catch nbsp etc.
    glue_re = re.compile(r'\b([А-ЯіІѢѲѴЁ])[ \t\u00A0\u202F]+([а-яіѣѳѵъьё])')
    body = glue_re.sub(r'\1\2', body)
    return body

def html_to_markdownish_sim(content, title="Test", url="http://example"):
    s = content
    # Remove noisy (simplified, assume no)
    # ... skip for sim
    replacements = [
        (r'(?i)<\s*h1\b[^>]*>', '\n# '),
        (r'(?i)<\s*/\s*h1\s*>', '\n\n'),
        (r'(?i)<\s*h2\b[^>]*>', '\n## '),
        (r'(?i)<\s*/\s*h2\s*>', '\n\n'),
        (r'(?i)<\s*h3\b[^>]*>', '\n### '),
        (r'(?i)<\s*/\s*h3\s*>', '\n\n'),
        (r'(?i)<\s*br\b[^>]*>', '\n'),
        (r'(?i)<\s*/\s*p\s*>', '\n\n'),
        (r'(?i)<\s*p\b[^>]*>', '\n\n'),
        (r'(?i)<\s*/\s*div\s*>', '\n'),
        (r'(?i)<\s*/\s*center\s*>', '\n'),
        (r'(?i)<\s*li\b[^>]*>', '\n- '),
        (r'(?i)</\s*tr\s*>', '\n'),
        (r'(?i)</\s*td\s*>', ' | '),
    ]
    for pat, repl in replacements:
        s = re.sub(pat, repl, s)
    # Drop remaining tags -> " "
    s = re.sub(r'(?is)<[^>]+>', ' ', s)
    # decode entities (simplified, assume no or use html.unescape)
    import html
    s = html.unescape(s)
    s = s.replace('\r', '\n')
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r'[\u00A0\u202F]+', ' ', s)
    s = re.sub(r'\n[ \t]+', '\n', s)
    s = re.sub(r'\n{3,}', '\n\n', s)
    body = derazryadka_text(s.strip())
    # Glue first letter (as in main.rs , note: this is duplicate of above in standalone)
    # Use explicit ws to catch nbsp etc.
    glue_re = re.compile(r'\b([А-ЯіІѢѲѴЁ])[ \t\u00A0\u202F]+([а-яіѣѳѵъьё])')
    body = glue_re.sub(r'\1\2', body)
    # punct cleanup
    body = re.sub(r' ([.,;:!?)\]»”])', r'\1', body)
    body = re.sub(r'([(\[«“]) ', r'\1', body)
    return f"# {title}\n\nSource: {url}\n\n---\n\n{body}\n"

# Test cases from user
tests = [
    "Въ іюнѣ 1889",
    "Около Рождества 1889",
    "В ъ іюнѣ 1889",
    "О коло Рождества 1889",
    "Р обертъ Стивенсонъ",
    "Т акъ какъ воздухъ",
    "Н едаромъ критики говорятъ о Стивенсонѣ",
    "П рекрасенъ и самый стиль",
    "Л итературный успѣхъ",
    "З дѣсь, среди сказочно прекрасной природы",
    "С ъ дѣтства увлекавшійся обширной литературой о морскихъ",
    "и о зарытыхъ кладахъ",
    "Алипіемъ и соотечественниками и учениками",
]

print("Testing derazryadka_text + glue:")
for t in tests:
    fixed = derazryadka_text(t)
    print(f"IN:  {repr(t)}")
    print(f"OUT: {repr(fixed)}")
    print()

# New tests for razryadka false positive with 1-letter connector + raz word
print("Testing razryadka with connector before raz phrase (should not glue connector):")
raz_connector_tests = [
    ("и о з а р ы т ы х ъ кладахъ", "и о зарытыхъ кладахъ"),
    ("литературой о м о р с к и х ъ", "литературой о морскихъ"),
    ("Прекрасенъ и с а м ы й стиль", "Прекрасенъ и самый стиль"),
    ("говорятъ о С т и в е н с о н ѣ", "говорятъ о Стивенсонѣ"),
    ("Алипіемъ и с о о т е ч е с т в е н н и к а м и", "Алипіемъ и соотечественниками"),
]
for inp, expected in raz_connector_tests:
    fixed = derazryadka_text(inp)
    print(f"IN:  {repr(inp)}")
    print(f"OUT: {repr(fixed)} (expected {repr(expected)})")
    assert fixed == expected, f"Failed for {inp}"
print("All raz connector tests passed.")

print("\n\nSimulating html_to_markdownish with tag split example:")
# Simulate HTML with split first letters
html_samples = [
    "<p><b>В</b>ъ іюнѣ 1889 года, онъ затѣялъ</p>",
    "<p><span>О</span>коло Рождества 1889 г. онъ впервые</p>",
    "<p><i>Р</i>обертъ Стивенсонъ родился 13-го ноября</p>",
    "<p><b>Т</b>акъ какъ воздухъ въ Шотландіи</p>",
    "<p><span>Н</span>едаромъ критики говорятъ о Стивенсонѣ</p>",
    "<p><b>П</b>рекрасенъ и самый стиль Стивенсона</p>",
    "<p><span>Л</span>итературный успѣхъ, выпавшій на долю</p>",
    "<p><b>З</b>дѣсь, среди сказочно прекрасной природы,</p>",
    "<p><span>С</span>ъ дѣтства увлекавшійся обширной литературой о морскихъ</p>",
    "<p>Оставленныхъ на нихъ, <b>и</b> о зарытыхъ кладахъ.</p>",  # note lower и
]

for h in html_samples:
    md = html_to_markdownish_sim(h)
    # extract body
    body = md.split('---\n\n')[1].strip() if '---\n\n' in md else md
    print(f"HTML: {h}")
    print(f"BODY: {repr(body)}")
    print()
