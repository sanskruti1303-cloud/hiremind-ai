import hashlib
import re

from app.services.matching import compare_profile_to_job


RESOURCE_LINKS = {
    "html": ("MDN HTML learning area", "Structure accessible web pages with semantic HTML.", "Beginner", "https://developer.mozilla.org/en-US/docs/Learn_web_development/Core/Structuring_content"),
    "css": ("MDN CSS learning area", "Style pages and build responsive layouts.", "Beginner", "https://developer.mozilla.org/en-US/docs/Learn_web_development/Core/Styling_basics"),
    "javascript": ("MDN JavaScript guide", "Learn core language features, browser APIs, and asynchronous code.", "Beginner to advanced", "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Guide"),
    "accessibility": ("MDN accessibility", "Make interfaces usable with keyboards and assistive technologies.", "Beginner", "https://developer.mozilla.org/en-US/docs/Web/Accessibility"),
    "react": ("React Learn", "Build interfaces from reusable components and manage UI state.", "Beginner to intermediate", "https://react.dev/learn"),
    "git": ("GitHub Skills", "Practice Git, repositories, branches, and collaboration.", "Beginner", "https://skills.github.com/"),
    "testing": ("pytest getting started", "Write and run automated tests for Python code.", "Beginner", "https://docs.pytest.org/en/stable/getting-started.html"),
    "python": ("Python tutorial", "Learn Python syntax, data structures, modules, and files.", "Beginner", "https://docs.python.org/3/tutorial/"),
    "sql": ("W3Schools SQL tutorial", "Query tables, filter data, and combine records.", "Beginner", "https://www.w3schools.com/sql/"),
    "spreadsheets": ("Microsoft Excel help", "Organize data and use formulas, tables, and charts.", "Beginner", "https://support.microsoft.com/en-us/excel"),
    "statistics": ("Khan Academy statistics", "Understand averages, distributions, and uncertainty.", "Beginner", "https://www.khanacademy.org/math/statistics-probability"),
    "data visualization": ("Matplotlib tutorials", "Create charts and communicate patterns in data.", "Beginner to intermediate", "https://matplotlib.org/stable/tutorials/"),
    "flask": ("Flask tutorial", "Build a small web application with routes and templates.", "Beginner to intermediate", "https://flask.palletsprojects.com/en/stable/tutorial/"),
    "rest apis": ("MDN HTTP overview", "Understand requests, responses, methods, and status codes.", "Beginner to intermediate", "https://developer.mozilla.org/en-US/docs/Web/HTTP/Overview"),
    "machine learning": ("Google Machine Learning Crash Course", "Learn model training, validation, and common ML concepts.", "Intermediate", "https://developers.google.com/machine-learning/crash-course"),
    "scikit-learn": ("Scikit-learn tutorials", "Build and evaluate practical machine-learning models.", "Intermediate", "https://scikit-learn.org/stable/tutorial/index.html"),
    "tensorflow": ("TensorFlow tutorials", "Follow runnable examples for neural networks and model training.", "Intermediate", "https://www.tensorflow.org/tutorials"),
    "model evaluation": ("Scikit-learn model evaluation", "Choose metrics and check model quality and limitations.", "Intermediate", "https://scikit-learn.org/stable/modules/model_evaluation.html"),
}

SKILL_ALIASES = {
    "javascript": ("javascript", "ecmascript", "js"),
    "html": ("html", "html5"),
    "css": ("css", "css3"),
    "spreadsheets": ("excel", "spreadsheet", "spreadsheets", "google sheets"),
    "statistics": ("statistics", "statistical", "probability"),
    "data visualization": ("data visualization", "visualization", "tableau", "power bi", "matplotlib", "plotly"),
    "rest apis": ("rest api", "rest apis", "restful api", "http api"),
    "machine learning": ("machine learning", "ml"),
    "model evaluation": ("model evaluation", "model validation", "evaluation metrics"),
}

ROLE_GUIDES = {
    "frontend-developer": {
        "aliases": ("frontend developer", "front end developer", "front-end developer", "web developer", "ui developer"),
        "title": "Frontend Developer",
        "description": "Build the parts of websites people see and use, including layouts, forms, and interactive features.",
        "skills": ("HTML", "CSS", "JavaScript", "Accessibility", "Git", "React", "Testing"),
        "stages": (
            ("Foundation", "2 weeks", (
                ("Build a semantic profile page", "Create a page with headings, links, lists, and a form; navigate it using only a keyboard."),
                ("Practice CSS basics", "Style the page with spacing, readable colors, and a layout that works on a phone."),
            )),
            ("Core skills", "3 weeks", (
                ("Practice JavaScript fundamentals", "Write small functions, arrays, and objects; explain each function in plain language."),
                ("Make a page interactive", "Add form validation and one interactive feature without copying a complete solution."),
            )),
            ("Practical implementation", "3 weeks", (
                ("Use browser developer tools", "Inspect a page, fix two layout issues, and record what caused each issue."),
                ("Connect a public API", "Fetch public data, show loading and error states, and avoid putting secrets in browser code."),
            )),
            ("Portfolio development", "3 weeks", (
                ("Build a responsive portfolio project", "Create a job-search dashboard or accessible portfolio using reusable components."),
                ("Test and publish the project", "Check mobile and keyboard use, write a README, and publish the source in GitHub."),
            )),
            ("Interview preparation", "2 weeks", (
                ("Explain frontend fundamentals", "Practice explaining the DOM, responsive design, accessibility, and browser requests."),
                ("Complete a timed UI exercise", "Build a small interface from a written prompt, then describe trade-offs and tests."),
            )),
            ("Job readiness", "1 week", (
                ("Update resume evidence", "Describe the project, tools, your contribution, and one result without overstating experience."),
                ("Prepare applications", "Tailor your resume to two roles and rehearse a concise project walkthrough."),
            )),
        ),
        "projects": (
            ("Accessible job search", "Build a responsive job list with search, filters, saved items, and keyboard-friendly controls."),
            ("Portfolio with project case studies", "Publish two projects with screenshots, a short problem statement, and testing notes."),
        ),
        "interview_topics": ("HTML semantics and forms", "CSS layout and responsive design", "JavaScript DOM and async requests", "Accessibility and keyboard testing", "Explaining a project decision"),
    },
    "data-analyst": {
        "aliases": ("data analyst", "business analyst", "analytics analyst"),
        "title": "Data Analyst",
        "description": "Turn raw data into checked, understandable findings that help a team make decisions.",
        "skills": ("Spreadsheets", "SQL", "Python", "Statistics", "Data visualization", "Communication"),
        "stages": (
            ("Foundation", "2 weeks", (
                ("Learn how datasets are organized", "Open a public CSV and identify rows, columns, missing values, and what each field means."),
                ("Practice spreadsheet formulas", "Use filters, sorting, and basic formulas to answer three questions about the dataset."),
            )),
            ("Core skills", "3 weeks", (
                ("Write SQL queries", "Practice SELECT, WHERE, GROUP BY, and JOIN on a small sample database."),
                ("Learn basic statistics", "Calculate averages and percentages, then explain when each can be misleading."),
            )),
            ("Practical implementation", "3 weeks", (
                ("Clean a public dataset", "Document missing values and duplicates, and keep a reproducible copy of each cleaning step."),
                ("Check a result with two methods", "Answer one business question in SQL and verify it with a spreadsheet or Python."),
            )),
            ("Portfolio development", "3 weeks", (
                ("Create an analysis case study", "Use a public dataset, write documented SQL, and include charts with clear labels."),
                ("Explain the recommendation", "Write a one-page summary separating observed facts from possible explanations."),
            )),
            ("Interview preparation", "2 weeks", (
                ("Practice SQL and metrics questions", "Solve joins and aggregation tasks, and explain how you would validate the output."),
                ("Present a data story", "Give a five-minute project walkthrough and answer questions about assumptions and limitations."),
            )),
            ("Job readiness", "1 week", (
                ("Show evidence on your resume", "List tools and outcomes from your analysis project; do not claim business impact you did not measure."),
                ("Tailor two applications", "Match each resume bullet to a requirement in the role description and prepare questions for the team."),
            )),
        ),
        "projects": (
            ("Public dataset investigation", "Ask one specific question, analyze a trusted public dataset, and publish SQL plus a clear summary."),
            ("Decision dashboard", "Build a small dashboard with labeled metrics, filters, and a note explaining data limitations."),
        ),
        "interview_topics": ("SQL joins and aggregation", "Data cleaning and missing values", "Averages and distributions", "Chart choice and accessibility", "Explaining assumptions and uncertainty"),
    },
    "python-developer": {
        "aliases": ("python developer", "backend developer", "back-end developer", "back end developer"),
        "title": "Python Developer",
        "description": "Write and maintain Python software, often including APIs, data storage, tests, and automation.",
        "skills": ("Python", "Git", "SQL", "Flask", "REST APIs", "Testing"),
        "stages": (
            ("Foundation", "2 weeks", (
                ("Practice core Python", "Write small scripts using functions, dictionaries, loops, and clear error messages."),
                ("Use Git for each exercise", "Create commits with descriptive messages and practice reviewing your own changes."),
            )),
            ("Core skills", "3 weeks", (
                ("Build a small Flask route", "Create a form or JSON endpoint with input validation and understandable responses."),
                ("Learn SQL basics", "Create a small table, add sample rows, and write queries that filter and sort results."),
            )),
            ("Practical implementation", "3 weeks", (
                ("Connect an API to a database", "Build create/read/update operations and validate data before it is saved."),
                ("Add automated tests", "Test normal input, invalid input, and one boundary case for each endpoint."),
            )),
            ("Portfolio development", "3 weeks", (
                ("Build a documented service", "Create a role-relevant API with a database, tests, and clear setup instructions."),
                ("Review reliability", "Add logging for failures, check dependency versions, and document what the service does not handle."),
            )),
            ("Interview preparation", "2 weeks", (
                ("Explain Python and API choices", "Practice data structures, exceptions, HTTP status codes, and database transactions."),
                ("Solve a timed coding task", "Clarify input/output, implement a small solution, and test normal and edge cases."),
            )),
            ("Job readiness", "1 week", (
                ("Prepare a project walkthrough", "Explain the request flow, database design, tests, and one trade-off you would revisit."),
                ("Tailor your resume", "Connect each listed Python skill to a project, coursework, or work example."),
            )),
        ),
        "projects": (
            ("Job application tracker API", "Build an API with validated records, SQL storage, user-scoped access, and automated tests."),
            ("Useful command-line tool", "Automate a repetitive task, handle invalid files safely, and document example commands."),
        ),
        "interview_topics": ("Python collections and functions", "Exceptions and input validation", "HTTP and REST APIs", "SQL joins and transactions", "Testing and debugging"),
    },
    "ai-engineer": {
        "aliases": ("ai engineer", "machine learning engineer", "ml engineer"),
        "title": "AI Engineer",
        "description": "Build software that uses machine-learning models, measure its quality, and explain where it can fail.",
        "skills": ("Python", "Statistics", "Machine learning", "Scikit-learn", "TensorFlow", "Model evaluation", "Git"),
        "stages": (
            ("Foundation", "3 weeks", (
                ("Refresh Python and data handling", "Load a small public dataset and inspect types, missing values, and possible leakage."),
                ("Review statistics basics", "Explain averages, variance, and why a test set must stay separate from training."),
            )),
            ("Core skills", "4 weeks", (
                ("Train a baseline model", "Use scikit-learn to split data, train a simple model, and compare it with a baseline."),
                ("Learn model evaluation", "Choose a metric that fits the task and explain false positives and false negatives."),
            )),
            ("Practical implementation", "4 weeks", (
                ("Run a reproducible experiment", "Fix random seeds, record settings, and compare one change at a time."),
                ("Inspect model limitations", "Check performance across relevant groups or data slices and document uncertainty."),
            )),
            ("Portfolio development", "4 weeks", (
                ("Build a small end-to-end ML project", "Create a tested prediction service using public data and clearly documented assumptions."),
                ("Publish a model card", "Explain intended use, evaluation data, known limitations, and cases where the model should not be used."),
            )),
            ("Interview preparation", "2 weeks", (
                ("Practice ML fundamentals", "Explain data leakage, overfitting, validation, metrics, and monitoring in plain language."),
                ("Review a model scenario", "Describe how you would test a model before launch and respond to a quality regression."),
            )),
            ("Job readiness", "1 week", (
                ("Prepare a technical walkthrough", "Show code, evaluation results, and one limitation you discovered and addressed."),
                ("Tailor applications", "Map each role requirement to evidence in your project or coursework."),
            )),
        ),
        "projects": (
            ("Reproducible text classifier", "Train a modest baseline on public text data and report precision, recall, and limitations."),
            ("Model evaluation report", "Compare two approaches on a clearly separated test set and explain which errors matter most."),
        ),
        "interview_topics": ("Train/validation/test splits", "Overfitting and data leakage", "Precision, recall, and calibration", "Feature and model trade-offs", "Responsible limits and monitoring"),
    },
}

CUSTOM_STAGES = (
    ("Foundation", "2 weeks", (
        ("Map the role requirements", "Review the closest job description and list three skills that appear repeatedly."),
        ("Choose a baseline skill", "Pick one missing requirement and find an official guide or established learning resource before studying it."),
    )),
    ("Core skills", "3 weeks", (
        ("Practice the first role skill", "Complete one small exercise using a skill from the target role's requirements."),
        ("Practice the next role skill", "Explain the tool or concept in your own words and note one question to investigate."),
    )),
    ("Practical implementation", "3 weeks", (
        ("Build a small role-related artifact", "Use one target skill to solve a specific problem and keep notes on your decisions."),
        ("Review the result", "Ask a peer to review it, fix one issue, and record what changed."),
    )),
    ("Portfolio development", "3 weeks", (
        ("Create a portfolio project", "Build one useful project based on a real role requirement and document its limits."),
        ("Publish evidence", "Write a short README with setup steps, screenshots or sample output, and your contribution."),
    )),
    ("Interview preparation", "2 weeks", (
        ("Practice role-specific explanations", "Use the job description to create three practice questions and answer them aloud."),
        ("Rehearse a project example", "Explain the problem, your actions, result, and one trade-off in under five minutes."),
    )),
    ("Job readiness", "1 week", (
        ("Tailor your resume", "Connect each listed requirement to honest evidence from your work, study, or projects."),
        ("Plan applications", "Choose two suitable openings and prepare a concise project example for each."),
    )),
)


def _normalize(value):
    return re.sub(r"\s+", " ", (value or "").casefold()).strip()


def _slug(value):
    slug = re.sub(r"[^a-z0-9]+", "-", _normalize(value)).strip("-")[:48]
    digest = hashlib.sha1(_normalize(value).encode("utf-8")).hexdigest()[:8]
    return f"{slug or 'career'}-{digest}"


def _skill_present(skill, text):
    normalized = _normalize(text)
    aliases = SKILL_ALIASES.get(skill.casefold(), (skill.casefold(),))
    for alias in aliases:
        if re.fullmatch(r"[a-z0-9+#.]+", alias):
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", normalized):
                return True
        elif alias in normalized:
            return True
    return False


def _job_skills(job):
    if not job:
        return []
    return [skill.strip() for skill in re.split(r"[,;\n|]", job.required_skills or "") if skill.strip()]


def _select_track(goal):
    normalized = _normalize(goal)
    for key, guide in ROLE_GUIDES.items():
        if any(alias in normalized for alias in guide["aliases"]):
            return key, guide
    return None, None


def _select_job(goal, jobs):
    normalized = _normalize(goal)
    if not normalized:
        return None
    exact = [job for job in jobs if _normalize(job.title) in normalized or normalized in _normalize(job.title)]
    if exact:
        return max(exact, key=lambda job: len(_normalize(job.title)))
    goal_words = set(re.findall(r"[a-z0-9]+", normalized))
    ranked = []
    for job in jobs:
        title_words = set(re.findall(r"[a-z0-9]+", _normalize(job.title)))
        overlap = len(goal_words & title_words) / max(1, len(goal_words | title_words))
        if overlap >= 0.3:
            ranked.append((overlap, job))
    return max(ranked, key=lambda item: item[0])[1] if ranked else None


def _resources_for(skills):
    resources = []
    seen = set()
    for skill in skills:
        resource = RESOURCE_LINKS.get(skill.casefold())
        if resource and resource[3] not in seen:
            resources.append({
                "skill": skill,
                "title": resource[0],
                "learn": resource[1],
                "difficulty": resource[2],
                "url": resource[3],
            })
            seen.add(resource[3])
    if not resources:
        resources.append({
            "skill": "Your target role",
            "title": "O*NET occupational information",
            "learn": "Review typical tasks and skills for the occupation, then compare them with target job descriptions.",
            "difficulty": "Beginner",
            "url": "https://www.onetonline.org/",
        })
    return resources


def build_career_plan(profile, jobs):
    goal = (profile.career_goal or "").strip() or "a role you choose"
    goal_job = _select_job(goal, jobs)
    track_key, guide = _select_track(goal)
    if not guide and goal_job:
        track_key, guide = _select_track(goal_job.title)

    required = list(guide["skills"]) if guide else _job_skills(goal_job)
    for skill in _job_skills(goal_job):
        if _normalize(skill) not in {_normalize(existing) for existing in required}:
            required.append(skill)
    required = required[:12]

    profile_text = " ".join((
        profile.skills or "", profile.experience or "", profile.projects or "",
        profile.certifications or "", profile.education or "", profile.resume_text or "",
    ))
    matched = [skill for skill in required if _skill_present(skill, profile_text)]
    missing = [skill for skill in required if skill not in matched]
    if goal_job:
        match = compare_profile_to_job(profile, goal_job)["score"]
    else:
        match = round(100 * len(matched) / len(required)) if required else 0

    if not required:
        required = ["Role fundamentals", "Tools used in the role", "Problem-solving"]
        missing = list(required)
        matched = []
    if len(matched) >= max(4, round(len(required) * 0.7)) and profile.experience:
        level = "Building professional experience"
    elif len(matched) >= 2 or profile.projects:
        level = "Developing core skills"
    else:
        level = "Beginner or early-stage"

    raw_stages = guide["stages"] if guide else CUSTOM_STAGES
    estimated_weeks = sum(int(re.search(r"\d+", duration).group()) for _, duration, _ in raw_stages)
    roadmap_key = track_key or (f"job-{goal_job.id}" if goal_job else _slug(goal))
    stages = []
    all_tasks = []
    elapsed_weeks = 1
    for stage_index, (title, duration, task_specs) in enumerate(raw_stages, 1):
        stage_weeks = int(re.search(r"\d+", duration).group())
        tasks = []
        for task_index, (task_title, description) in enumerate(task_specs, 1):
            week_start = elapsed_weeks + ((task_index - 1) * stage_weeks // len(task_specs))
            week_end = max(
                week_start,
                elapsed_weeks + (task_index * stage_weeks // len(task_specs)) - 1,
            )
            task = {
                "id": f"{roadmap_key}-s{stage_index}-t{task_index}",
                "title": task_title,
                "description": description,
                "stage": title,
                "week_label": f"Week {week_start}" if week_start == week_end else f"Weeks {week_start}-{week_end}",
            }
            tasks.append(task)
            all_tasks.append(task)
        stages.append({"title": title, "duration": duration, "tasks": tasks})
        elapsed_weeks += stage_weeks

    projects = guide["projects"] if guide else (
        ("Role-related case study", f"Choose a problem from a {goal} job description, build a small solution, and document what you learned."),
        ("Portfolio evidence", "Publish a second example that demonstrates a different requirement and includes clear setup notes."),
    )
    interview_topics = guide["interview_topics"] if guide else (
        "Core concepts in the target job description",
        "Explaining one project and your decisions",
        "Problem-solving and trade-offs",
        "Behavioral examples using Situation, Task, Action, Result",
    )
    summary = guide["description"] if guide else (
        f"This plan prepares you for {goal}. "
        + (f"It uses the requirements from the closest opening, {goal_job.title} at {goal_job.company}." if goal_job else "Add or choose a related opening to make the skill list more specific.")
    )
    next_task = next((task for task in all_tasks if task["id"]), None)

    return {
        "target": guide["title"] if guide else goal,
        "description": summary,
        "job": goal_job,
        "match": match,
        "level": level,
        "required_skills": required,
        "matched": matched,
        "missing": missing,
        "resources": _resources_for(required),
        "stages": stages,
        "tasks": all_tasks,
        "projects": [{"title": title, "description": description} for title, description in projects],
        "interview_topics": interview_topics,
        "roadmap_key": roadmap_key,
        "estimated_weeks": estimated_weeks,
        "next_action": next_task["title"] if next_task else "Choose a target role.",
        "progress": {"completed": 0, "total": len(all_tasks), "percentage": 0},
    }
