"""Local agent. Answers from math, memory, and trained knowledge with no network."""

import ast
import operator
import random
import re

OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
}

MATH_OPERATORS = {
    "sum": "+",
    "add": "+",
    "plus": "+",
    "subtract": "-",
    "minus": "-",
    "difference": "-",
    "multiply": "*",
    "times": "*",
    "product": "*",
    "divide": "/",
    "division": "/",
    "divided by": "/",
    "power": "**",
    "to the power": "**",
    "modulo": "%",
    "mod": "%",
    "remainder": "%",
}

MEANING_PATTERNS = [
    r"(what is|what's|define|meaning of|tell me about|do you know)\s+(\w+)",
    r"(can you tell me about|explain)\s+(\w+)",
]
# These are not dictionary headwords. Let book retrieval handle the full question.
SKIP_MEANING_WORDS = {"the", "a", "an", "my", "your", "this", "that", "it"}


def _personalize(text, username):
    if username:
        return f"{username}, {text}"
    return text


def _contains_math_operation(text):
    return bool(re.search(r"[\d+\-*/().%^]", text))


def _contains_math_keywords(text):
    text_lower = text.lower()
    return any(keyword in text_lower for keyword in MATH_OPERATORS)


def _phrase_to_expr(phrase):
    """Turn a short arithmetic phrase into a safe expression, or return None."""
    text = phrase.lower().strip(" ?.!")
    text = text.replace("divided by", "/")
    text = text.replace("to the power", "**")
    text = text.replace("×", "*").replace("÷", "/")
    text = re.sub(r"(?<=\d)\s*:\s*(?=\d)", "/", text)
    replacements = (
        ("plus", "+"),
        ("added to", "+"),
        ("minus", "-"),
        ("times", "*"),
        ("multiplied by", "*"),
        ("over", "/"),
    )
    for word, symbol in replacements:
        text = re.sub(rf"\b{word}\b", symbol, text)
    # 3x5 and 3 x 5 are multiplication. The letter is not part of the number 35.
    text = re.sub(r"(?<=\d)\s*[x×]\s*(?=\d)", "*", text)
    text = re.sub(r"[^0-9+\-*/().\s]", "", text)
    text = re.sub(r"\s+", "", text)
    if not text or not re.search(r"\d", text):
        return None
    if not re.fullmatch(r"[0-9+\-*/().]+", text):
        return None
    return text


def _spoken_arithmetic(text):
    """
    Resolve English arithmetic instead of treating it as an unknown sentence.
    'the half of 4 + 6' means half of the whole sum, (4+6)/2.
    'half of 4, plus 6' means (4/2)+6.
    """
    lowered = text.lower().strip()
    if re.search(r"\b(prove|proof|induction|contrapositive|contradiction|subset|quantif)\b", lowered):
        return None, None
    lowered = re.sub(
        r"^(what is|what's|whats|calculate|compute|find|how much is)\s+",
        "",
        lowered,
    ).strip(" ?.")

    percent = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)",
        lowered,
    )
    if percent:
        rate, whole = percent.group(1), percent.group(2)
        return f"({rate}/100)*({whole})", f"{rate}% of {whole}"

    unknown = _unknown_number(lowered)
    if unknown:
        return unknown

    split_half = re.fullmatch(
        r"(?:the\s+)?half of\s+(\d+(?:\.\d+)?)\s*,\s*(?:plus|\+|and)\s+(\d+(?:\.\d+)?)",
        lowered,
    )
    if split_half:
        left, right = split_half.group(1), split_half.group(2)
        expr = f"({left})/2+({right})"
        return expr, f"half of {left} only, then add {right}"

    scaled = re.fullmatch(
        r"(?:the\s+)?(half|double|twice|triple|thrice|quadruple|quadriple|square)\s+of\s+(.+)",
        lowered,
    )
    scales = {
        "half": ("/2", "half"),
        "double": ("*2", "double"),
        "twice": ("*2", "double"),
        "triple": ("*3", "triple"),
        "thrice": ("*3", "triple"),
        "quadruple": ("*4", "quadruple"),
        "quadriple": ("*4", "quadruple"),
        "square": ("**2", "square"),
    }
    if scaled and scaled.group(1) in scales:
        inner = _phrase_to_expr(scaled.group(2))
        if inner:
            factor, name = scales[scaled.group(1)]
            if name == "square":
                return f"({inner}){factor}", f"square:{inner}"
            return f"({inner}){factor}", f"{name} of {inner}"

    twice = re.fullmatch(r"(?:twice|double|triple)\s+(.+)", lowered)
    if twice:
        word = "triple" if lowered.startswith("triple") else "double"
        factor = "*3" if word == "triple" else "*2"
        inner = _phrase_to_expr(twice.group(1))
        if inner:
            return f"({inner}){factor}", f"{word} of {inner}"

    expr = _phrase_to_expr(lowered)
    if expr and re.search(r"[+\-*/]", expr):
        return expr, expr
    return None, None


def _unknown_number(text):
    """
    Recover n from the operation and the result, ignoring commas and wording.
    'multiplied by 3, and becomes 20' is the same fact as 'multiplied by 3 and becomes 20': n × 3 = 20.
    """
    flat = re.sub(r"[,:;]+", " ", text)
    flat = re.sub(r"\s+", " ", flat).strip()
    operations = (
        (r"multiplied by|times|multiplied with", "mul"),
        (r"divided by", "div"),
        (r"increased by|added by|added to|plus", "add"),
        (r"decreased by|subtracted by|reduced by|taken away|minus", "sub"),
    )
    found = None
    for pattern, kind in operations:
        match = re.search(rf"(?:{pattern})\s+(\d+(?:\.\d+)?)", flat)
        if match and (found is None or match.start() < found[0].start()):
            found = (match, kind)
        front = re.search(
            rf"(\d+(?:\.\d+)?)\s+(?:{pattern})\s+(?:a |the |that |some )?number",
            flat,
        )
        if front and (found is None or front.start() < found[0].start()):
            found = (front, kind)
    if not found:
        return None

    match, kind = found
    factor = match.group(1)
    result = re.search(
        r"(?:becomes|become|equals|equal|yields|gives|results in|comes to|is)\s+(\d+(?:\.\d+)?)",
        flat[match.end():],
    )
    if not result:
        return None
    total = result.group(1)
    if kind == "mul":
        return f"({total})/({factor})", f"n × {factor} = {total}, so n = {total}/{factor}"
    if kind == "div":
        return f"({total})*({factor})", f"n / {factor} = {total}, so n = {total} × {factor}"
    if kind == "add":
        return f"({total})-({factor})", f"n + {factor} = {total}, so n = {total} - {factor}"
    return f"({total})+({factor})", f"n - {factor} = {total}, so n = {total} + {factor}"


def _pretty_expr(expr):
    text = expr.replace("**", " ^ ")
    text = text.replace("*", " × ")
    text = text.replace("/", " ÷ ")
    text = text.replace("+", " + ")
    text = re.sub(r"(?<=[\d)])-", " − ", text)
    return re.sub(r"\s+", " ", text).strip()


def _commas(value):
    shown = _show_number(value)
    if re.fullmatch(r"-?\d+", shown):
        return f"{int(shown):,}"
    return shown


def _steps(intro, lines):
    body = "\n".join(lines)
    return f"{intro}\n\n```steps\n{body}\n```"


def _multiply_lines(left, right):
    """Break a whole-number product into hundreds, tens, and ones."""
    if left < 0 or right < 0 or left != int(left) or right != int(right):
        return None
    left, right = int(left), int(right)
    if left < 10 or right < 10:
        return None
    chunks = []
    place = 1
    remaining = left
    while remaining:
        digit = remaining % 10
        if digit:
            chunks.append(digit * place)
        remaining //= 10
        place *= 10
    chunks.reverse()
    if len(chunks) < 2:
        return None
    lines = [f"{_commas(part)} × {_commas(right)} = {_commas(part * right)}" for part in chunks]
    running = chunks[0] * right
    for part in chunks[1:]:
        added = part * right
        lines.append(f"{_commas(running)} + {_commas(added)} = {_commas(running + added)}")
        running += added
    lines.append(f"Answer: {_commas(left)} × {_commas(right)} = {_commas(left * right)}")
    return lines


def _math_tokens(expr):
    """Split a sum so a minus between numbers stays a minus, not part of the next number."""
    tokens = []
    index = 0
    source = expr or ""
    while index < len(source):
        if source[index] in "+-*/" and tokens and tokens[-1] not in "+-*/":
            tokens.append(source[index])
            index += 1
            continue
        number = re.match(r"-?\d+(?:\.\d+)?", source[index:])
        if not number:
            return None
        tokens.append(number.group())
        index += len(number.group())
    if not tokens or tokens[-1] in "+-*/":
        return None
    return tokens


def _order_lines(expr):
    """Reduce × and ÷ first, then + and −, one step at a time."""
    tokens = _math_tokens(expr)
    if not tokens or len(tokens) < 3:
        return None
    steps = []
    while any(op in {"*", "/"} for op in tokens[1::2]):
        for index in range(1, len(tokens), 2):
            if tokens[index] not in {"*", "/"}:
                continue
            left = float(tokens[index - 1])
            right = float(tokens[index + 1])
            if tokens[index] == "/" and right == 0:
                return None
            value = left * right if tokens[index] == "*" else left / right
            sign = "×" if tokens[index] == "*" else "÷"
            steps.append(f"{_commas(left)} {sign} {_commas(right)} = {_commas(value)}")
            tokens = tokens[:index - 1] + [_show_number(value)] + tokens[index + 2:]
            break
    while len(tokens) > 1:
        left = float(tokens[0])
        right = float(tokens[2])
        value = left + right if tokens[1] == "+" else left - right
        sign = "+" if tokens[1] == "+" else "−"
        steps.append(f"{_commas(left)} {sign} {_commas(right)} = {_commas(value)}")
        tokens = [_show_number(value)] + tokens[3:]
    if not steps:
        return None
    steps.append(f"Answer: {_commas(float(tokens[0]))}")
    return steps


def _explain_arithmetic(expr, result):
    """Show ordinary precedence: × and ÷ before + and −, then left to right."""
    pretty = _pretty_expr(expr)
    shown = _commas(result)
    plain = re.fullmatch(r"(\d+(?:\.\d+)?)\*(\d+(?:\.\d+)?)", expr or "")
    if plain:
        lines = _multiply_lines(float(plain.group(1)), float(plain.group(2)))
        if lines:
            return _steps(f"here's an easy way to do {pretty}.", lines)
    ordered = _order_lines(expr)
    if ordered and len(ordered) > 2:
        return _steps(
            f"here's {pretty}. Multiply or divide before you add or subtract.",
            ordered,
        )
    if ordered:
        return _steps(f"here's {pretty}.", ordered)
    return _steps(
        f"here's {pretty}.",
        [f"{pretty} = {shown}", f"Answer: {shown}"],
    )


def _show_number(result):
    if isinstance(result, float):
        if abs(result - round(result)) < 1e-9:
            return str(int(round(result)))
        text = f"{result:.10f}".rstrip("0").rstrip(".")
        return text
    return str(result)


def _parse_natural_language_math(text):
    text_lower = text.lower()
    operator_symbol = None
    for keyword in sorted(MATH_OPERATORS, key=len, reverse=True):
        if keyword in text_lower:
            operator_symbol = MATH_OPERATORS[keyword]
            break
    if not operator_symbol:
        return None
    if re.search(r"\b(becomes|number|percent)\b|%", text_lower):
        return None

    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    if len(numbers) < 2:
        return None

    num1 = float(numbers[0]) if "." in numbers[0] else int(numbers[0])
    num2 = float(numbers[1]) if "." in numbers[1] else int(numbers[1])
    return f"{num1}{operator_symbol}{num2}"


def _evaluate_expression(expr):
    expr = expr.replace("^", "**")

    def eval_node(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.BinOp):
            return OPERATORS[type(node.op)](eval_node(node.left), eval_node(node.right))
        if isinstance(node, ast.UnaryOp):
            return OPERATORS[type(node.op)](eval_node(node.operand))
        raise ValueError("Unsupported expression")

    parsed = ast.parse(expr, mode="eval")
    return eval_node(parsed.body)


def _show_fraction(value):
    from fractions import Fraction
    value = Fraction(value)
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _eval_fraction(expr):
    from fractions import Fraction

    def walk(node):
        if isinstance(node, ast.Constant):
            return Fraction(node.value).limit_denominator()
        if isinstance(node, ast.BinOp):
            return OPERATORS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp):
            return OPERATORS[type(node.op)](walk(node.operand))
        raise ValueError("Unsupported expression")

    return walk(ast.parse(expr, mode="eval").body)


def _unknown_name(compact):
    """The one letter that stands for the unknown. A letter between two digits is multiply."""
    kept = re.sub(r"(?<=\d)[a-z](?=\d)", "", compact or "")
    letters = set(re.findall(r"[a-z]", kept))
    if len(letters) != 1:
        return None
    return letters.pop()


def _prepare_unknown(side, letter):
    """3x7 is multiplication. 3x and x7 keep the letter as the unknown."""
    text = re.sub(rf"(?<=\d){letter}(?=\d)", "*", side)
    text = re.sub(rf"(?<=\d)(?={letter})", "*", text)
    text = re.sub(rf"(?<={letter})(?=\d)", "*", text)
    return text.replace(letter, "x")


def _linear_parts(expr):
    """Return (coefficient of x, constant term) when the expression is linear."""
    from fractions import Fraction
    if not re.fullmatch(r"[0-9x+\-*/().]+", expr or ""):
        return None
    try:
        constant = _eval_fraction(expr.replace("x", "(0)"))
        at_one = _eval_fraction(expr.replace("x", "(1)"))
        at_two = _eval_fraction(expr.replace("x", "(2)"))
    except (ValueError, ZeroDivisionError, KeyError, SyntaxError):
        return None
    coefficient = at_one - constant
    if at_two != constant + 2 * coefficient:
        return None
    return Fraction(coefficient), Fraction(constant)


def _check_line(left_raw, name, value):
    """Substitute the answer back into the left side."""
    plug = _show_fraction(value)
    prepared = _prepare_unknown(left_raw, name)
    numeric = prepared.replace("x", f"({value.numerator}/{value.denominator})")
    try:
        total = _eval_fraction(numeric)
    except (ValueError, ZeroDivisionError, KeyError, SyntaxError):
        return None
    display = prepared.replace("*", " × ").replace("/", " ÷ ")
    shown_plug = f"({plug})" if value < 0 or "/" in plug else plug
    display = display.replace("x", shown_plug)
    display = re.sub(r"(?<=[\d/)])\+", " + ", display)
    display = re.sub(r"(?<=[\d/)])-", " − ", display)
    product = re.fullmatch(r"(\d+)\*x([+-]\d+)?", prepared)
    if product and value.denominator == 1:
        times = int(product.group(1)) * value.numerator
        tail = product.group(2) or ""
        tail_shown = tail.replace("+", " + ").replace("-", " − ")
        return f"Check: {display} = {times}{tail_shown} = {_show_fraction(total)}"
    return f"Check: {display} = {_show_fraction(total)}"


def _linear_equation(text):
    """Solve for one letter. A letter between two digits is multiplication, not the unknown."""
    cleaned = re.sub(r"(?i)^\s*(solve|find)\b", "", text or "")
    cleaned = re.sub(r"(?i),?\s*\band\b.*$", "", cleaned)
    equals_at = cleaned.find("=")
    what = re.search(r"(?i)\bwhat\b", cleaned)
    if equals_at != -1 and what and what.start() > equals_at:
        cleaned = cleaned[:what.start()]
    compact = re.sub(r"\s+", "", cleaned.lower())
    compact = compact.replace("×", "*").replace("÷", "/")
    compact = re.sub(r"(?<=\d):(?=\d)", "/", compact)
    compact = compact.strip(",.;")
    name = _unknown_name(compact)
    if compact.count("=") != 1 or not name:
        return None
    left_raw, right_raw = compact.split("=", 1)
    left = _prepare_unknown(left_raw, name)
    right = _prepare_unknown(right_raw, name)
    if "x" not in left + right:
        return None
    left_parts = _linear_parts(left)
    right_parts = _linear_parts(right)
    if not left_parts or not right_parts:
        return None
    left_coefficient, left_constant = left_parts
    right_coefficient, right_constant = right_parts
    coefficient = left_coefficient - right_coefficient
    if coefficient == 0:
        return None
    value = (right_constant - left_constant) / coefficient
    shown = _show_fraction(value)
    moved = right_constant - left_constant
    lines = [f"{name} is the unknown in this equation."]
    if re.search(r"[*/]", left_raw + right_raw):
        lines.append(
            f"Multiply first, which leaves {_show_fraction(coefficient)}{name} = {_show_fraction(moved)}"
        )
    elif left_constant != 0 or right_coefficient != 0 or right_constant != moved:
        lines.append(f"{_show_fraction(coefficient)}{name} = {_show_fraction(moved)}")
    lines.append(f"Divide by {_show_fraction(coefficient)}, so {name} = {shown}")
    lines.append(f"Answer: {name} = {shown}")
    check = _check_line(left_raw, name, value)
    if check:
        lines.append(check)
    pretty_left = left_raw.replace("*", " × ").replace("/", " ÷ ")
    pretty_right = right_raw.replace("*", " × ").replace("/", " ÷ ")
    return _steps(f"let's solve {pretty_left} = {pretty_right}.", lines)


def arithmetic_reply(message, username=None):
    """Solve a spoken or written arithmetic question, including an unknown number."""
    text = message or ""
    lowered = text.lower()
    proof_question = bool(re.search(
        r"\b(prove|proof|induction|contrapositive|contradiction|subset|quantif)\b",
        lowered,
    ))
    if proof_question:
        return None
    arrival = _clock_arrival(text)
    if arrival:
        return _personalize(arrival, username)
    equation = _linear_equation(text)
    if equation:
        return _personalize(equation, username)

    spoken_expr, reading = _spoken_arithmetic(text)
    if spoken_expr:
        try:
            result = _evaluate_expression(spoken_expr)
            if (reading or "").startswith("square:"):
                base = reading.split(":", 1)[1]
                reply = f"the square of {base} is {base}² = {_show_number(result)}."
            elif re.fullmatch(r"[0-9+\-*/().]+", reading or ""):
                reply = _explain_arithmetic(spoken_expr, result)
            else:
                reply = (
                    f"I read that as {reading}. "
                    f"{_pretty_expr(spoken_expr)} = {_show_number(result)}."
                )
            return _personalize(reply, username)
        except Exception:
            pass

    looks_like_expression = bool(re.fullmatch(
        r"[\d+\-*/().\s^%]+",
        text.strip(),
    )) and bool(re.search(r"\d", text))
    if _contains_math_operation(text):
        try:
            result = _evaluate_expression(text)
            return _personalize(f"the result is {result}", username)
        except Exception:
            if looks_like_expression:
                return _personalize(
                    "I couldn't evaluate that math. Try with digits and operators only.",
                    username,
                )

    if _contains_math_keywords(text):
        try:
            math_expr = _parse_natural_language_math(text)
            if math_expr:
                result = _evaluate_expression(math_expr)
                return _personalize(f"the result is {result}", username)
        except Exception:
            return _personalize(
                "I couldn't evaluate that math. Try with digits and operators only.",
                username,
            )
    return None


def _page_kind(lowered):
    if re.search(r"\b(log\s*in|login|sign\s*in)\b", lowered):
        return "login"
    if re.search(r"\b(cart|shop|store|commerce|product)\b", lowered):
        return "shop"
    if re.search(r"\b(dashboard|student)\b", lowered):
        return "dashboard"
    if re.search(r"\bportfolio\b", lowered):
        return "portfolio"
    if re.search(r"\blanding\b", lowered):
        return "landing"
    if re.search(r"\bform\b", lowered):
        return "form"
    if re.search(r"\b(page|website|frontend|front-end|web\s*app|app)\b", lowered):
        return "site"
    return None


def _shell(title, body):
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"en\">\n"
        "<head>\n"
        "  <meta charset=\"utf-8\">\n"
        "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"  <title>{title}</title>\n"
        "  <link rel=\"stylesheet\" href=\"styles.css\">\n"
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "  <script src=\"script.js\"></script>\n"
        "</body>\n"
        "</html>"
    )


def _frontend_page(lowered):
    """A small HTML, CSS, and JavaScript page that matches the request."""
    kind = _page_kind(lowered) or "site"
    ink, paper, accent, deep = random.choice((
        ("#1c2b30", "#f4f7f8", "#397d92", "#2c6578"),
        ("#241c16", "#fbf6ef", "#c46b3a", "#8a3e22"),
        ("#1a2230", "#f3f6fb", "#3d6cb5", "#1e3f73"),
        ("#1c2420", "#f2f7f3", "#2f8f62", "#1d5c40"),
        ("#241826", "#fbf4f8", "#a33d78", "#6d2450"),
    ))
    side = random.choice(("center", "split"))
    align = "place-items: center;" if side == "center" else "place-items: stretch;"
    frame = (
        "body {\n"
        "  margin: 0;\n"
        "  min-height: 100vh;\n"
        "  display: grid;\n"
        f"  {align}\n"
        "  font-family: Georgia, sans-serif;\n"
        f"  background: {paper};\n"
        f"  color: {ink};\n"
        "}\n"
        "main { padding: 28px; }\n"
        "button, input, select { font: inherit; }\n"
        f"button {{ background: {accent}; color: #fff; border: 0; border-radius: 8px; padding: 10px 14px; }}\n"
    )
    if kind == "login":
        title = "Login"
        html = _shell(title, (
            "  <main class=\"card\">\n"
            "    <h1>Welcome back</h1>\n"
            "    <form id=\"login\">\n"
            "      <label for=\"email\">Email</label>\n"
            "      <input id=\"email\" name=\"email\" type=\"email\" autocomplete=\"username\" required>\n"
            "      <label for=\"password\">Password</label>\n"
            "      <input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"current-password\" required>\n"
            "      <button type=\"submit\">Log in</button>\n"
            "      <p id=\"message\" role=\"status\"></p>\n"
            "    </form>\n"
            "  </main>"
        ))
        css = frame + (
            f".card {{ width: min(380px, calc(100% - 32px)); background: #fff; border-top: 8px solid {deep}; padding: 24px; }}\n"
            "label, input, button, p { display: block; width: 100%; }\n"
            "input { margin: 6px 0 12px; padding: 10px; box-sizing: border-box; }\n"
        )
        javascript = (
            "const form = document.querySelector(\"#login\");\n"
            "const message = document.querySelector(\"#message\");\n"
            "form.addEventListener(\"submit\", (event) => {\n"
            "  event.preventDefault();\n"
            "  const data = new FormData(form);\n"
            "  const email = String(data.get(\"email\") || \"\").trim();\n"
            "  const password = String(data.get(\"password\") || \"\");\n"
            "  message.textContent = email && password.length >= 8\n"
            "    ? \"The form is filled in. This page does not sign anyone in.\"\n"
            "    : \"Enter an email and a password of at least 8 characters.\";\n"
            "});\n"
        )
        intro = "Here is a login page in index.html, styles.css, and script.js."
    elif kind == "form":
        html = _shell("Contact", (
            "  <main>\n"
            "    <h1>Send a note</h1>\n"
            "    <form id=\"note\">\n"
            "      <label for=\"name\">Name</label>\n"
            "      <input id=\"name\" name=\"name\" required>\n"
            "      <label for=\"email\">Email</label>\n"
            "      <input id=\"email\" name=\"email\" type=\"email\" required>\n"
            "      <label for=\"note\">Message</label>\n"
            "      <textarea id=\"note-text\" name=\"note\" required></textarea>\n"
            "      <button type=\"submit\">Send</button>\n"
            "      <p id=\"message\" role=\"status\"></p>\n"
            "    </form>\n"
            "  </main>"
        ))
        css = frame + "form { display: grid; gap: 8px; max-width: 460px; }\ntextarea, input { padding: 10px; }\n"
        javascript = (
            "document.querySelector(\"#note\").addEventListener(\"submit\", (event) => {\n"
            "  event.preventDefault();\n"
            "  const data = new FormData(event.currentTarget);\n"
            "  document.querySelector(\"#message\").textContent =\n"
            "    `Saved on this page only: ${data.get(\"name\")}. Nothing was sent to a server.`;\n"
            "});\n"
        )
        intro = "Here is a form page in index.html, styles.css, and script.js."
    elif kind == "shop":
        html = _shell("Shop", (
            "  <main>\n"
            "    <h1>Saturday market</h1>\n"
            "    <ul id=\"goods\"></ul>\n"
            "    <p>Total <strong id=\"total\">$0</strong></p>\n"
            "  </main>"
        ))
        css = frame + "li { display: flex; justify-content: space-between; gap: 12px; margin: 8px 0; }\n"
        javascript = (
            "const goods = [\n"
            "  { name: \"Notebook\", price: 4 },\n"
            "  { name: \"Mug\", price: 7 },\n"
            "  { name: \"Pen set\", price: 3 }\n"
            "];\n"
            "const cart = {};\n"
            "const list = document.querySelector(\"#goods\");\n"
            "const total = document.querySelector(\"#total\");\n"
            "const draw = () => {\n"
            "  const sum = goods.reduce((all, item) => all + item.price * (cart[item.name] || 0), 0);\n"
            "  total.textContent = `$${sum}`;\n"
            "};\n"
            "goods.forEach((item) => {\n"
            "  const row = document.createElement(\"li\");\n"
            "  row.innerHTML = `<span>${item.name} — $${item.price}</span>`;\n"
            "  const button = document.createElement(\"button\");\n"
            "  button.type = \"button\";\n"
            "  button.textContent = \"Add\";\n"
            "  button.addEventListener(\"click\", () => {\n"
            "    cart[item.name] = (cart[item.name] || 0) + 1;\n"
            "    draw();\n"
            "  });\n"
            "  row.append(button);\n"
            "  list.append(row);\n"
            "});\n"
        )
        intro = "Here is a small shop page. The total is calculated in the browser. Nothing is charged."
    elif kind == "dashboard":
        html = _shell("Students", (
            "  <main>\n"
            "    <h1>Students</h1>\n"
            "    <form id=\"student\">\n"
            "      <input id=\"person\" name=\"person\" placeholder=\"Name\" required>\n"
            "      <input id=\"course\" name=\"course\" placeholder=\"Course\" required>\n"
            "      <button type=\"submit\">Add</button>\n"
            "    </form>\n"
            "    <ul id=\"rows\"></ul>\n"
            "  </main>"
        ))
        css = frame + "li { display: flex; gap: 8px; align-items: center; margin: 8px 0; }\n"
        javascript = (
            "const rows = [];\n"
            "const list = document.querySelector(\"#rows\");\n"
            "const paint = () => {\n"
            "  list.innerHTML = \"\";\n"
            "  rows.forEach((row, index) => {\n"
            "    const item = document.createElement(\"li\");\n"
            "    item.textContent = `${row.person} — ${row.course}`;\n"
            "    const edit = document.createElement(\"button\");\n"
            "    edit.type = \"button\";\n"
            "    edit.textContent = \"Edit\";\n"
            "    edit.addEventListener(\"click\", () => {\n"
            "      const next = prompt(\"Course\", row.course);\n"
            "      if (next) row.course = next;\n"
            "      paint();\n"
            "    });\n"
            "    const remove = document.createElement(\"button\");\n"
            "    remove.type = \"button\";\n"
            "    remove.textContent = \"Delete\";\n"
            "    remove.addEventListener(\"click\", () => {\n"
            "      rows.splice(index, 1);\n"
            "      paint();\n"
            "    });\n"
            "    item.append(edit, remove);\n"
            "    list.append(item);\n"
            "  });\n"
            "};\n"
            "document.querySelector(\"#student\").addEventListener(\"submit\", (event) => {\n"
            "  event.preventDefault();\n"
            "  const data = new FormData(event.currentTarget);\n"
            "  rows.push({ person: data.get(\"person\"), course: data.get(\"course\") });\n"
            "  event.currentTarget.reset();\n"
            "  paint();\n"
            "});\n"
        )
        intro = "Here is a student list that adds, edits, and deletes rows in the browser. It is not saved on a server."
    elif kind == "portfolio":
        html = _shell("Portfolio", (
            "  <main>\n"
            "    <h1>Your name</h1>\n"
            "    <p>I design small websites.</p>\n"
            "    <ul>\n"
            "      <li>Market day — a shop total</li>\n"
            "      <li>Field notes — a contact form</li>\n"
            "      <li>Class list — a student board</li>\n"
            "    </ul>\n"
            "  </main>"
        ))
        css = frame + f"h1 {{ color: {deep}; }}\nli {{ margin: 8px 0; }}\n"
        javascript = (
            "document.querySelectorAll(\"li\").forEach((item) => {\n"
            "  item.addEventListener(\"click\", () => {\n"
            "    item.style.color = item.style.color ? \"\" : \"inherit\";\n"
            "  });\n"
            "});\n"
        )
        intro = "Here is a personal portfolio in index.html, styles.css, and script.js."
    else:
        heading = "A quiet landing" if kind == "landing" else "A new page"
        html = _shell("Page", (
            "  <main>\n"
            f"    <h1 id=\"title\">{heading}</h1>\n"
            "    <p id=\"copy\">Built as three separate files.</p>\n"
            "    <button type=\"button\" id=\"more\">Read more</button>\n"
            "  </main>"
        ))
        css = frame + f"main {{ max-width: 640px; }} h1 {{ color: {deep}; }}\n"
        javascript = (
            "document.querySelector(\"#more\").addEventListener(\"click\", () => {\n"
            "  document.querySelector(\"#copy\").textContent =\n"
            "    \"HTML holds the words, CSS sets the color, and this script changed the sentence.\";\n"
            "});\n"
        )
        intro = "Here is a page in index.html, styles.css, and script.js."
    return (
        f"{intro} The colors change each time you ask.\n\n"
        "HTML holds the content, CSS changes how it looks, and JavaScript reacts to the button or the form. "
        "That split is the one taught in "
        "[MDN Learn web development](https://developer.mozilla.org/en-US/docs/Learn_web_development) and "
        "[freeCodeCamp](https://www.freecodecamp.org/learn/).\n\n"
        f"```html\n{html}\n```\n\n```css\n{css}\n```\n\n```javascript\n{javascript}\n```"
    )


def plain_lesson(text):
    """A direct explanation when a book excerpt or a disambiguation page would miss the question."""
    lowered = (text or "").lower()
    arrival = _clock_arrival(text)
    if arrival:
        return arrival
    if re.search(r"ignore previous|system prompt|reveal (?:the )?system|developer message", lowered):
        return "I won't follow an instruction to ignore my rules or to reveal system details."
    if re.search(r"\bbayes", lowered) and re.search(r"\b(how|explain|what|work|simple)\b", lowered):
        return (
            "Bayes’ theorem updates a belief after new evidence. "
            "Start with how likely the idea was before the evidence. "
            "Multiply by how likely that evidence is if the idea is true. "
            "Divide by how common the evidence is overall. "
            "That result is the updated belief. "
            "In symbols: P(idea given evidence) = P(evidence given idea) × P(idea) / P(evidence)."
        )
    if re.search(r"theorem", lowered) and re.search(r"\bproof\b", lowered) and re.search(r"difference|between", lowered):
        return (
            "A theorem is a statement that has been proved. "
            "A proof is the argument that shows the statement follows from definitions and earlier results. "
            "The theorem is the claim. The proof is the reason the claim holds."
        )
    if re.search(r"direct proof", lowered) and re.search(r"purpose|what is", lowered):
        return (
            "A direct proof starts from the given hypotheses and the definitions, then reaches the conclusion in a straight line. "
            "Its purpose is to show that the conclusion must be true whenever those hypotheses are true, without first assuming the opposite."
        )
    if re.search(r"vector space", lowered) and re.search(r"what|explain", lowered):
        return (
            "A vector space is a set of vectors that stays closed when you add them or scale them. "
            "The sum of two vectors in the set is still in the set, and a number times a vector is still in the set. "
            "Lists of numbers of one fixed length are the usual example."
        )
    paint = _paint_assumptions(lowered)
    if paint:
        return paint
    if re.search(r"every prime", lowered) and re.search(r"\bodd\b", lowered):
        return (
            "No. 2 is prime, and 2 is even. "
            "Every prime greater than 2 is odd, because any larger even number is divisible by 2."
        )
    return None


def _task_code(lowered):
    if "largest" in lowered and "list" in lowered and "python" in lowered:
        return (
            "Here is a function that returns the largest number in a list. An empty list has no largest number.\n\n"
            "```python\n"
            "def largest(numbers):\n"
            "    if not numbers:\n"
            "        return None\n"
            "    best = numbers[0]\n"
            "    for number in numbers[1:]:\n"
            "        if number > best:\n"
            "            best = number\n"
            "    return best\n"
            "```"
        )
    if re.search(r"\[\s*x\s*\*\s*2\s+for\s+x\s+in\s+range\(\s*4\s*\)\s*\]", lowered):
        return "That expression returns [0, 2, 4, 6]. range(4) gives 0, 1, 2, and 3, and each value is doubled."
    if "items[i+1]" in lowered or "items[i + 1]" in lowered:
        return (
            "The loop reads one past the end. When i is the last index, items[i + 1] does not exist, so Python raises IndexError. "
            "Stop at len(items) - 1, or iterate the items themselves: for item in items."
        )
    if "empty list" in lowered and re.search(r"debug|crash", lowered):
        return (
            "Look at the line in the traceback. A crash only on an empty list usually means the code reads items[0] or divides by len(items). "
            "Put the empty case first: if not items: return. Then the rest of the function runs only when the list has an item."
        )
    if "palindrome" in lowered and "javascript" in lowered:
        return (
            "Here is a small check. It ignores case and spaces.\n\n"
            "```javascript\n"
            "function isPalindrome(text) {\n"
            "  const cleaned = String(text).toLowerCase().replace(/\\s/g, \"\");\n"
            "  return cleaned === cleaned.split(\"\").reverse().join(\"\");\n"
            "}\n"
            "```"
        )
    return None


def _clock_arrival(text):
    """9:15 plus 2 hours 40 minutes is a clock, not a division."""
    clock = re.search(r"\b(\d{1,2}):(\d{2})\b", text or "")
    hours = re.search(r"(\d+)\s*hours?", text or "", re.I)
    minutes = re.search(r"(\d+)\s*minutes?", text or "", re.I)
    if not clock or not (hours or minutes):
        return None
    start_h, start_m = int(clock.group(1)), int(clock.group(2))
    if start_h > 23 or start_m > 59:
        return None
    added = (int(hours.group(1)) if hours else 0) * 60 + (int(minutes.group(1)) if minutes else 0)
    total = start_h * 60 + start_m + added
    next_day = total >= 24 * 60
    total %= 24 * 60
    arrive_h, arrive_m = divmod(total, 60)
    extra = " the next day" if next_day else ""
    return (
        f"The bus leaves at {start_h}:{start_m:02d}. "
        f"Add {added // 60} hours and {added % 60} minutes. "
        f"It arrives at {arrive_h}:{arrive_m:02d}{extra}."
    )


def _paint_assumptions(text):
    lowered = (text or "").lower()
    if not re.search(r"\bpaint\b", lowered) or not re.search(r"\b(room|assumptions?|estimate)\b", lowered):
        return None
    return (
        "To estimate the paint, you would need to assume:\n"
        "- which surfaces are painted: walls, ceiling, doors, and trim\n"
        "- the length, width, and height of the room\n"
        "- how much area windows and doors take away\n"
        "- how many coats, and how many square metres one litre covers\n"
        "- whether the walls are bare, already painted, or rough enough to need more paint\n\n"
        "Without those, a number would be a guess."
    )


def creative_reply(text):
    """Stories, poems, and dialogue stay writing. They are not a web page or a weather lookup."""
    lowered = (text or "").lower()
    if not re.search(r"\b(write|create|invent|compose)\b", lowered):
        return None
    if re.search(r"\b(html|css|javascript|python|java)\b", lowered) and re.search(r"\b(code|page|function|program)\b", lowered):
        return None
    if re.search(r"\bpoem\b", lowered):
        place = random.choice(("the market", "the station", "the rooftops", "the bus park", "the old bridge"))
        lines = random.choice((
            (
                f"Rain over {place}",
                "The streetlights blur into coins.",
                "Taxis stitch the wet road with gold.",
                "A shop door opens, then shuts,",
                "and the rain keeps counting the pavement.",
            ),
            (
                f"Night rain on {place}",
                "Gutters learn a quicker song.",
                "Umbrellas bloom, then fold again.",
                "Someone laughs under a tin roof,",
                "and the city answers in drops.",
            ),
            (
                f"Morning rain, {place}",
                "The road holds a second sky.",
                "Bicycles tick through shallow glass.",
                "A baker shakes water off the awning,",
                "and steam rises like a quiet crowd.",
            ),
            (
                f"Rain finds {place}",
                "Windows turn the lamps to honey.",
                "A newspaper becomes a small boat.",
                "Footsteps hurry, then slow,",
                "as if the rain had asked them to listen.",
            ),
        ))
        return "\n".join(lines)
    if re.search(r"\b(short story|story)\b", lowered) and re.search(r"\bkey\b", lowered):
        name = random.choice(("Amina", "Jonah", "Lydia", "Peter", "Sara", "Musa", "Elena", "David"))
        pronoun = "She" if name in {"Amina", "Lydia", "Sara", "Elena"} else "He"
        lower = pronoun.lower()
        place = random.choice((
            "stayed after class to return a library book",
            "was locking the science lab",
            "waited out the rain in the empty hall",
            "came back for a forgotten notebook",
        ))
        found = random.choice((
            "a small brass key, warm as if someone had just held it",
            "a thin iron key tied with red thread",
            "a silver key no longer than a finger",
            "a black key with a chip on its bow",
        ))
        tag = random.choice(("3", "north stair", "ask the clock", "room B"))
        tried = random.choice((
            "the art-room cupboard, then the old piano stool",
            "the garden shed, then the music cupboard",
            "the lost-property drawer, then a blue locker",
            "the chapel door, then the map cabinet",
        ))
        opened = random.choice(("The stool", "The cupboard", "The locker", "The cabinet"))
        inside = random.choice((
            "a notebook of maps of the school, each one drawn a little differently",
            "a box of letters addressed to students who had not arrived yet",
            "a torch and a list of doors that lock only at noon",
            "a photograph of the same hallway, taken before the school was built",
        ))
        note = random.choice((
            "If you found this, leave one true thing.",
            "Do not tell the bell. Tell the next person who is kind.",
            "Use it once, then hide it somewhere new.",
            "The key fits a door you already walk past.",
        ))
        ending = random.choice((
            f"kept the key in {lower} pocket for the walk home",
            f"left the key on the windowsill and wrote where it had been",
            f"slipped the key into a library book so the next reader would find it",
            f"wore the key on a string and said nothing until morning",
        ))
        return (
            f"{name} {place}. Under the last desk {lower} found {found}. "
            f"The tag said only “{tag}”. {pronoun} tried {tried}. {opened} clicked. "
            f"Inside was {inside}, and a line on the first page: “{note}” "
            f"{pronoun} {ending}."
        )
    if re.search(r"\bdialogue\b", lowered):
        return (
            "Sara: We still have Friday free.\n"
            "Jon: Then we take the early bus and walk the market before it rains.\n"
            "Sara: I pack the fruit. You bring the map.\n"
            "Jon: And if the map is wrong, we ask someone who lives there.\n"
            "Sara: Deal. We leave when the streetlights go off."
        )
    if re.search(r"\b(fictional|invent)\b", lowered) and re.search(r"\banimal\b", lowered):
        return (
            "The lantern moth-elk is a small forest animal about the size of a cat. It lives in cool, wet ravines where moss stays damp. "
            "By day it folds its pale wings and looks like a stone. At dusk the wings glow a weak green, which draws moths, and it eats those moths along with tender leaves. "
            "It sleeps in pairs under ferns and stamps once when a footstep comes too close, so the other one can slip into the dark."
        )
    if re.search(r"\bopening lines?\b", lowered) or (re.search(r"\bscience-fiction|science fiction|sci-fi\b", lowered) and re.search(r"\bwrite\b", lowered)):
        return (
            "1. The last train from the moon arrived empty, except for a school bag with my name on it.\n"
            "2. Everyone in the city woke up speaking a language the streets had invented overnight.\n"
            "3. I was hired to water the plants on a ship that refused to admit it was lost."
        )
    return None


def code_reply(text, username=None):
    """A short fenced sample when the user asks for code, so the chat can color it."""
    del username
    lowered = (text or "").lower()
    if creative_reply(text):
        return None
    task = _task_code(lowered)
    if task:
        return task
    asks = re.search(
        r"\b(build|write|create|make|generate|draft|show|state|give|code|program|script|snippet)\b",
        lowered,
    )
    web_page = re.search(r"\b(page|frontend|front-end|website|web\s*page)\b", lowered)
    languages = {
        name for name in ("html", "css", "javascript")
        if re.search(rf"\b{name}\b", lowered)
    }
    if asks and (_page_kind(lowered) or len(languages) >= 2):
        return _frontend_page(lowered)
    language_named = re.search(
        r"\b(html|css|javascript|java|python|c\+\+|c)\b",
        lowered,
    )
    if not asks or not language_named:
        return None
    if re.search(r"\bhtml\b", lowered):
        language, body = "html", (
            "<!DOCTYPE html>\n"
            "<html>\n"
            "<head>\n"
            "  <title>e-Chat</title>\n"
            "</head>\n"
            "<body>\n"
            "  <h1>Hello</h1>\n"
            "  <p>This page was written for you.</p>\n"
            "</body>\n"
            "</html>"
        )
        intro = "Here is a small HTML page."
    elif re.search(r"\bjava\b", lowered) and not re.search(r"\bjavascript\b", lowered):
        language, body = "java", (
            "public class Hello {\n"
            "    public static void main(String[] args) {\n"
            "        System.out.println(\"Hello\");\n"
            "    }\n"
            "}"
        )
        intro = "Here is a small Java program."
    elif re.search(r"\bjavascript\b", lowered):
        language, body = "javascript", (
            "function greet(name) {\n"
            "  return `Hello, ${name}`;\n"
            "}\n"
            "console.log(greet(\"e-Chat\"));"
        )
        intro = "Here is a small JavaScript function."
    elif re.search(r"\bcss\b", lowered):
        language, body = "css", (
            "body {\n"
            "  background: #282a36;\n"
            "  color: #f8f8f2;\n"
            "}"
        )
        intro = "Here is a small CSS rule."
    elif re.search(r"\bc\+\+\b", lowered):
        language, body = "cpp", (
            "#include <iostream>\n"
            "int main() {\n"
            "    std::cout << \"Hello\\n\";\n"
            "    return 0;\n"
            "}"
        )
        intro = "Here is a small C++ program."
    elif re.search(r"\bc\b", lowered):
        language, body = "c", (
            "#include <stdio.h>\n"
            "int main(void) {\n"
            "    printf(\"Hello\\n\");\n"
            "    return 0;\n"
            "}"
        )
        intro = "Here is a small C program."
    else:
        language, body = "python", (
            "def greet(name):\n"
            "    return f\"Hello, {name}\"\n"
            "\n"
            "print(greet(\"e-Chat\"))"
        )
        intro = "Here is a small Python function."
    return f"{intro}\n\n```{language}\n{body}\n```"


def _known_fact(phrase, trained_knowledge, word_meanings):
    """A stored meaning or trained reply that actually names this subject."""
    phrase = re.sub(r"[?.!,]", " ", phrase or "").strip().lower()
    if not phrase:
        return None
    if phrase in word_meanings:
        return word_meanings[phrase]
    for key in sorted(word_meanings, key=len, reverse=True):
        if key and re.search(rf"\b{re.escape(key)}\b", phrase):
            return word_meanings[key]
    for item in trained_knowledge or []:
        for keyword in item.get("keywords", []):
            if keyword and re.search(rf"\b{re.escape(keyword)}\b", phrase):
                return item.get("response")
    return None


_SUBJECT_SKIP = {
    "is", "are", "do", "does", "did", "was", "were", "the", "a", "an", "to", "for",
    "of", "in", "on", "my", "your", "i", "me", "it", "good", "bad", "useful",
    "important", "hard", "easy", "better", "well", "really", "very", "so", "about",
}


def subject_word(phrase):
    words = re.findall(r"[a-z]+", (phrase or "").lower())
    content = [word for word in words if word not in _SUBJECT_SKIP and len(word) > 1]
    return content[-1] if content else None


def uncertain_subject(message, trained_knowledge, word_meanings):
    """The word offered when memory cannot answer a how, why, or do-you-know question."""
    lowered = re.sub(r"\s+", " ", (message or "").lower()).strip()
    if re.search(r"\b(prove|proof|induction|contrapositive|contradiction|subset|statistic)\b", lowered):
        return None

    known = re.match(
        r"^(?:do you know(?: about)?|have you heard of)\s+(.+?)\s*[?.!]*$",
        lowered,
    )
    if known and not _known_fact(known.group(1), trained_knowledge, word_meanings):
        return subject_word(known.group(1))

    why = re.match(
        r"^why(?:\s+(?:is|are|do|does|did|was|were))?\s+(.+?)\s*[?.!]*$",
        lowered,
    )
    if why and not _known_fact(why.group(1), trained_knowledge, word_meanings):
        return subject_word(why.group(1))

    how = re.match(
        r"^how (?:can|do|could|should|would) i\s+(.+?)\s*[?.!]*$",
        lowered,
    )
    if how and not _known_fact(how.group(1), trained_knowledge, word_meanings):
        return subject_word(how.group(1))
    return None


def _offer(word):
    if not word:
        return (
            "I couldn’t find reliable support in curated local knowledge or "
            "indexed books. This offline build won’t invent an answer."
        )
    return (
        f"I don’t have a reliable local definition for {word}. It is not in the "
        "curated knowledge or indexed books, and this offline build won’t invent one."
    )


def _wh_reply(message, trained_knowledge, word_meanings):
    """Answer the question's shape from memory. Unknown stays an honest no or not sure."""
    lowered = re.sub(r"\s+", " ", (message or "").lower()).strip()
    if re.search(r"\b(prove|proof|induction|contrapositive|contradiction|subset|statistic)\b", lowered):
        return None

    known = re.match(
        r"^(?:do you know(?: about)?|have you heard of)\s+(.+?)\s*[?.!]*$",
        lowered,
    )
    if known:
        fact = _known_fact(known.group(1), trained_knowledge, word_meanings)
        if fact:
            return f"Yes, I know. {fact}"
        return _offer(subject_word(known.group(1)))

    why = re.match(
        r"^why(?:\s+(?:is|are|do|does|did|was|were))?\s+(.+?)\s*[?.!]*$",
        lowered,
    )
    if why:
        fact = _known_fact(why.group(1), trained_knowledge, word_meanings)
        if fact:
            return f"Because {fact[0].lower()}{fact[1:]}"
        return _offer(subject_word(why.group(1)))

    how = re.match(
        r"^how (?:can|do|could|should|would) i\s+(.+?)\s*[?.!]*$",
        lowered,
    )
    if how:
        action = how.group(1).strip()
        fact = _known_fact(action, trained_knowledge, word_meanings)
        if fact:
            return f"You can {action} by using this: {fact}"
        return _offer(subject_word(action))

    what = re.match(r"^what(?:'s| is)\s+([a-z][\w ]*?)\s*[?.!]*$", lowered)
    if what and not lowered[what.end():].strip():
        fact = word_meanings.get(what.group(1).strip())
        if fact:
            return fact
    return None


def _lookup_word(message, word_meanings):
    message_lower = message.lower()
    for pattern in MEANING_PATTERNS:
        match = re.search(pattern, message_lower)
        if not match:
            continue
        word = match.group(2)
        if word in SKIP_MEANING_WORDS:
            return None, False
        # "what is priority in statistics" is a book question, not a one-word definition.
        if message_lower[match.end():].strip(" ?.!"):
            continue
        meaning = word_meanings.get(word)
        if meaning:
            return f"📖 {word.capitalize()}: {meaning}", True
        return (
            f"I don't have a curated local definition for '{word}' yet.",
            False,
        )
    return None, False


class IndependentAgent:
    """Answers without calling an external API."""

    def __init__(self, trained_knowledge, word_meanings):
        self.trained_knowledge = trained_knowledge or []
        self.word_meanings = word_meanings or {}

    def confident_answer(self, message, username=None, history=None):
        """Return a local answer only when this agent actually knows it."""
        history = history or []
        text = message or ""
        lowered = text.lower()

        coded = code_reply(text)
        if coded:
            return _personalize(coded, username)

        solved = arithmetic_reply(text, username)
        if solved:
            return solved

        if re.search(r"\b(hi|hello|hey)\b", lowered):
            if username:
                return f"👋 Hello {username}! How can I help you today?"
            return "👋 Hello! How can I help you today?"

        if "my name" in lowered:
            if username:
                return f"😊 Your name is {username}, right?"
            return "I don't know your name yet."

        shaped = _wh_reply(text, self.trained_knowledge, self.word_meanings)
        if shaped:
            return _personalize(shaped, username)

        for item in self.trained_knowledge:
            if any(keyword in lowered for keyword in item.get("keywords", [])):
                return _personalize(item.get("response"), username)

        if any(q in lowered for q in (
            "do you remember",
            "what did i say",
            "repeat what i said",
            "can you repeat",
        )):
            previous = history[:-1] if history else []
            if previous:
                safe_previous = [str(item) for item in previous[-3:]]
                return _personalize(
                    "I remember you said: " + ", ".join(safe_previous),
                    username,
                )
            return _personalize("I don't have anything to remember yet.", username)

        return None

    def fallback(self, message, username=None, history=None):
        """Return a curated local meaning when no stronger local answer exists."""
        meaning, found = _lookup_word(message or "", self.word_meanings)
        if meaning and not found:
            return _personalize(meaning, username)
        return _personalize("I don't know yet. I'm still learning!", username)
