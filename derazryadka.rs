use anyhow::{Context, Result};
use clap::Parser;
use regex::Regex;
use std::fs;
use std::io::{self, Read, Write};
use std::path::PathBuf;

#[derive(Parser, Debug)]
#[command(
    version,
    about = "Распознавать и исправлять русскую разрядку / текстъ съ разставленными буквами",
    help_template = "{before-help}{name} {version}\n{about}\n\nУпотребленіе:\n  {usage}\n\nПараметры и доводы:\n{all-args}{after-help}"
)]
struct Args {
    /// Переписывать файлы на мѣстѣ. Безъ сего исправленный текстъ печатается въ stdout.
    #[arg(short = 'i', long)]
    in_place: bool,

    /// Только сообщать о файлахъ/строкахъ съ разрядкой, не выводя исправленнаго текста.
    #[arg(long)]
    detect_only: bool,

    /// Файлы для обработки. Если списокъ пустъ, обрабатывается stdin.
    files: Vec<PathBuf>,
}

fn main() -> Result<()> {
    let args = Args::parse();

    if args.files.is_empty() {
        let mut input = String::new();
        io::stdin().read_to_string(&mut input)?;
        let fixed = derazryadka_text(&input);
        if args.detect_only {
            if fixed != input {
                println!("stdin: razryadka detected");
            }
        } else {
            print!("{fixed}");
        }
        return Ok(());
    }

    for path in &args.files {
        let input = fs::read_to_string(path).with_context(|| format!("reading {}", path.display()))?;
        let fixed = derazryadka_text(&input);
        let changed = fixed != input;

        if args.detect_only {
            if changed {
                println!("{}: razryadka detected", path.display());
            }
            continue;
        }

        if args.in_place {
            if changed {
                let tmp = path.with_extension(format!(
                    "{}.tmp",
                    path.extension().and_then(|s| s.to_str()).unwrap_or("txt")
                ));
                fs::write(&tmp, fixed).with_context(|| format!("writing {}", tmp.display()))?;
                fs::rename(&tmp, path).with_context(|| format!("renaming {}", path.display()))?;
                eprintln!("fixed {}", path.display());
            }
        } else {
            io::stdout().write_all(fixed.as_bytes())?;
        }
    }

    Ok(())
}

fn derazryadka_text(input: &str) -> String {
    let chars: Vec<char> = input.chars().collect();
    let mut out = String::with_capacity(input.len());
    let mut i = 0usize;

    while i < chars.len() {
        if let Some(parsed) = parse_razryadka_phrase(&chars, i) {
            out.push_str(&parsed.text);
            i = parsed.end;
        } else {
            out.push(chars[i]);
            i += 1;
        }
    }

    // Repair split first letters (e.g. "В ъ" from emphasized initial in separate HTML tag)
    // Use explicit ws to catch nbsp etc.
    if let Ok(re) = Regex::new(r"\b([А-ЯіІѢѲѴЁ])[ \t\u{00A0}\u{202F}]+([а-яіѣѳѵъьё])") {
        out = re.replace_all(&out, "$1$2").into_owned();
    }
    out
}

struct RazryadkaParsed {
    text: String,
    end: usize,
}

fn parse_razryadka_phrase(chars: &[char], start: usize) -> Option<RazryadkaParsed> {
    let (first, mut i) = read_letter_cluster(chars, start)?;
    // Razryadka phrase can only start at the beginning of a "word" (after space/punct or start).
    // If previous char is alphabetic, this is mid-word (e.g. last letter of normal word + space + next),
    // reject to avoid chaining last-letter into following razryadka or connector (generalizes the
    // original "X и Y" false positive).
    if start > 0 && chars[start - 1].is_alphabetic() {
        return None;
    }
    let start_lower = first.to_lowercase();
    let mut words: Vec<String> = Vec::new();
    let mut current = first;
    let mut single_sep_count = 0usize;
    let mut word_break_count = 0usize;
    let mut total_letters = 1usize;
    let mut max_word_letters = 1usize;
    let mut current_word_letters = 1usize;

    loop {
        let sep_start = i;
        while i < chars.len() && is_razryadka_space(chars[i]) {
            i += 1;
        }
        let sep_len = i - sep_start;
        if sep_len == 0 {
            break;
        }

        let Some((next, next_i)) = read_letter_cluster(chars, i) else {
            i = sep_start;
            break;
        };

        if sep_len == 1 {
            // Only append if this appears to be a single-letter cluster (as in razryadka),
            // i.e. the char immediately after this cluster is NOT alphabetic (would mean
            // start of a normal multi-letter word, in which case we stop the raz phrase
            // before including its first letter, to avoid gluing e.g. first letter of
            // following word after raz, or in connector+raz cases).
            let is_start_of_longer_word = next_i < chars.len() && chars[next_i].is_alphabetic();
            if is_start_of_longer_word {
                i = sep_start;
                break;
            }
            current.push_str(&next);
            current_word_letters += 1;
            total_letters += 1;
            single_sep_count += 1;
            max_word_letters = max_word_letters.max(current_word_letters);
        } else {
            words.push(current);
            current = next;
            current_word_letters = 1;
            total_letters += 1;
            word_break_count += 1;
        }
        i = next_i;
    }

    max_word_letters = max_word_letters.max(current_word_letters);
    words.push(current);

    if single_sep_count < 2 {
        return None;
    }
    // Require >=4 clusters (3+ single seps) for pure single-sep phrases.
    // This avoids false positives on normal connectors like "X и Y" (3 clusters:
    // last-letter + "и" + first-letter), which previously got glued in markdown.
    if max_word_letters < 4 && !(word_break_count > 0 && total_letters >= 5) {
        return None;
    }

    // Avoid gluing common single-letter words ("и", "о") into a following
    // razryadka phrase. E.g. "и о зарытыхъ" (with raz on "зарытыхъ"), "литературой о морскихъ",
    // "Прекрасенъ и самый" etc. would otherwise become "иозарытыхъ", "литературойоморскихъ",
    // "Прекрасенъисамый" because the detector chains across the normal space.
    // Real razryadka that happens to start with "и" or "о" will instead get its first letter
    // left separated (e.g. "и стина" instead of "истина"), which is a lesser evil than
    // incorrect word gluing.
    if start_lower.chars().count() == 1 {
        let ch = start_lower.chars().next().unwrap();
        if ch == 'и' || ch == 'о' {
            return None;
        }
    }

    Some(RazryadkaParsed {
        text: words.join(" "),
        end: i,
    })
}

fn read_letter_cluster(chars: &[char], start: usize) -> Option<(String, usize)> {
    let first = *chars.get(start)?;
    if !first.is_alphabetic() {
        return None;
    }
    let mut s = String::new();
    s.push(first);
    let mut i = start + 1;
    while i < chars.len() && is_combining_mark(chars[i]) {
        s.push(chars[i]);
        i += 1;
    }
    Some((s, i))
}

fn is_combining_mark(c: char) -> bool {
    matches!(c as u32, 0x0300..=0x036F | 0x1AB0..=0x1AFF | 0x1DC0..=0x1DFF | 0x20D0..=0x20FF | 0xFE20..=0xFE2F)
}

fn is_razryadka_space(c: char) -> bool {
    c == ' ' || c == '\t' || c == '\u{00A0}' || c == '\u{202F}'
}

#[cfg(test)]
mod tests {
    use super::derazryadka_text;

    #[test]
    fn fixes_nbsp_razryadka() {
        assert_eq!(derazryadka_text("п\u{00A0}р\u{00A0}и\u{00A0}ш\u{00A0}е\u{00A0}л\u{00A0}ъ\u{00A0} \u{00A0}к\u{00A0}ъ"), "пришелъ къ");
    }

    #[test]
    fn keeps_normal_text() {
        assert_eq!(derazryadka_text("И русскій пророкъ"), "И русскій пророкъ");
    }

    #[test]
    fn keeps_normal_text_with_connector_i() {
        // These used to falsely trigger as 3-cluster razryadka and lose spaces around "и".
        assert_eq!(
            derazryadka_text("Алипіемъ и соотечественниками и учениками"),
            "Алипіемъ и соотечественниками и учениками"
        );
        assert_eq!(
            derazryadka_text("Александро-Невская и Кіево-Печерская"),
            "Александро-Невская и Кіево-Печерская"
        );
        assert_eq!(derazryadka_text("слово и слово"), "слово и слово");
        assert_eq!(derazryadka_text("а и в"), "а и в");
    }

    #[test]
    fn keeps_normal_text_with_connector_before_razryadka() {
        // These would falsely chain into long "word" (gluing "и"/"о" into following razryadka) without
        // the start-with-connector and lookback guards + is_start_of_longer_word check.
        // Note inputs have explicit spaces for the raz part to trigger detection.
        assert_eq!(
            derazryadka_text("Оставленныхъ на нихъ, и о з а р ы т ы х ъ кладахъ"),
            "Оставленныхъ на нихъ, и о зарытыхъ кладахъ"
        );
        assert_eq!(
            derazryadka_text("Съ дѣтства увлекавшійся обширной литературой о м о р с к и х ъ"),
            "Съ дѣтства увлекавшійся обширной литературой о морскихъ"
        );
        assert_eq!(
            derazryadka_text("Недаромъ критики говорятъ о С т и в е н с о н ѣ"),
            "Недаромъ критики говорятъ о Стивенсонѣ"
        );
        assert_eq!(
            derazryadka_text("Прекрасенъ и с а м ы й стиль"),
            "Прекрасенъ и самый стиль"
        );
        assert_eq!(
            derazryadka_text("и о з а р ы т ы х ъ кладахъ"),
            "и о зарытыхъ кладахъ"
        );
    }
}
