import re


def evaluate_answer(answer):
    text = (answer or "").strip()
    words = re.findall(r"\b[\w+#.-]+\b", text)
    if len(words) < 3:
        return 0, "Add a clear explanation with relevant steps or examples."
    specific_terms = {"because", "for example", "first", "then", "therefore", "trade-off", "test"}
    evidence = sum(1 for word in specific_terms if word in text.lower())
    score = min(100, round(25 + min(len(words), 100) * 0.45 + evidence * 4))
    if len(words) >= 12 and evidence:
        feedback = "A relevant explanation was provided. Review technical accuracy and support claims with concrete examples."
    else:
        feedback = "Expand the answer with your reasoning, a concrete example, and how you would verify the result."
    return score, feedback
