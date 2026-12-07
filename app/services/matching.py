import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


def compare_profile_to_job(profile, job):
    candidate_text = " ".join(
        (profile.skills or "", profile.experience or "", profile.projects or "", profile.resume_text or "")
    ).strip()
    required_text = " ".join((job.required_skills or "", job.description or "")).strip()
    if not candidate_text or not required_text:
        return {"score": 0, "matched_skills": [], "missing_skills": []}

    matrix = TfidfVectorizer(stop_words="english", ngram_range=(1, 2)).fit_transform(
        [candidate_text, required_text]
    )
    similarity = float(cosine_similarity(matrix[0:1], matrix[1:2])[0][0])
    required = {word.lower() for word in re.findall(r"[A-Za-z][A-Za-z+#.]{1,}", job.required_skills or "")}
    candidate = {word.lower() for word in re.findall(r"[A-Za-z][A-Za-z+#.]{1,}", candidate_text)}
    matched = sorted(required & candidate)
    missing = sorted(required - candidate)
    score = round(max(0, min(100, similarity * 70 + (len(matched) / max(len(required), 1)) * 30)))
    return {"score": score, "matched_skills": matched, "missing_skills": missing}
