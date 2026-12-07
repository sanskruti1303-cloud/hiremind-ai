import os

from docx import Document
from flask import current_app

from app import db
from app.models import ActivityLog, Application, CandidateProfile, ChatMessage, EmailLog, Interview, InterviewAnswer, Job, Notification, Question, SavedJob, User
from app.services.matching import compare_profile_to_job
from app.services.evaluation import evaluate_answer

QUESTION_DATA = [
    ("General", "Introduction", "Easy", "Tell me about yourself and the work you are most proud of."),
    ("General", "Behavioral", "Medium", "Describe a time you received difficult feedback and how you responded."),
    ("General", "Behavioral", "Medium", "Tell me about a disagreement on a team and how you resolved it."),
    ("General", "Situational", "Medium", "How would you prioritize two urgent tasks with the same deadline?"),
    ("General", "Aptitude", "Easy", "A service handles 120 requests per minute. How many requests does it handle in 15 minutes? Explain your reasoning."),
    ("General", "Reasoning", "Medium", "How would you investigate a sudden 30 percent drop in a product's daily active users?"),
    ("Software Engineer", "Programming", "Medium", "How would you find the first non-repeating character in a string? Discuss complexity."),
    ("Software Engineer", "Programming", "Hard", "Design an approach to merge overlapping time intervals and explain its time complexity."),
    ("Software Engineer", "Data Structures", "Medium", "When would you choose a hash map over a balanced tree?"),
    ("Software Engineer", "Systems", "Hard", "Describe how you would make an API endpoint idempotent and safe to retry."),
    ("Software Engineer", "Testing", "Medium", "What tests would you write for a function that validates an email address?"),
    ("Software Engineer", "Projects", "Medium", "Describe a production issue in a project and how you diagnosed its root cause."),
    ("Data Analyst", "SQL", "Medium", "How would you find the second-highest salary in a table using SQL?"),
    ("Data Analyst", "Statistics", "Medium", "Explain the difference between correlation and causation with an example."),
    ("Data Analyst", "Projects", "Medium", "How would you investigate missing values and decide whether to impute or exclude them?"),
    ("Data Analyst", "Communication", "Easy", "How would you explain an unexpected KPI change to a non-technical stakeholder?"),
    ("ML Engineer", "Machine Learning", "Hard", "How would you detect data leakage when evaluating a prediction model?"),
    ("ML Engineer", "Machine Learning", "Medium", "What is overfitting, and how would you reduce it?"),
    ("ML Engineer", "NLP", "Hard", "Describe a way to evaluate a text classification system beyond accuracy."),
    ("ML Engineer", "Projects", "Medium", "Explain a model deployment challenge you would expect and how you would monitor it."),
    ("Product Manager", "Product", "Medium", "How would you decide which of three competing product requests to prioritize?"),
    ("Product Manager", "Analytics", "Medium", "How would you design an experiment to evaluate a new onboarding flow?"),
    ("Product Manager", "Situational", "Hard", "Engineering estimates a feature at three months, while a key customer expects it next week. What do you do?"),
    ("Frontend Developer", "JavaScript", "Medium", "Explain how you would prevent unnecessary re-renders in a component-based interface."),
    ("Frontend Developer", "Accessibility", "Medium", "How would you make a keyboard-accessible modal dialog?"),
    ("Frontend Developer", "Web", "Hard", "Explain how you would diagnose a page that performs poorly on mobile."),
    ("Backend Developer", "API Design", "Medium", "How would you design pagination for an API with frequently changing records?"),
    ("Backend Developer", "Databases", "Hard", "Explain a database index trade-off and how you would confirm it improved a query."),
    ("Backend Developer", "Security", "Medium", "What steps would you take to validate and safely handle uploaded files?"),
    ("General", "Project", "Hard", "Describe a difficult technical project, the alternatives you considered, and the outcome."),
]


def seed_questions():
    existing = {question.prompt for question in Question.query.all()}
    for role, topic, difficulty, prompt in QUESTION_DATA:
        if prompt not in existing:
            db.session.add(Question(role=role, topic=topic, difficulty=difficulty, prompt=prompt))
    db.session.commit()


def reset_demo():
    demo_users = User.query.filter_by(is_demo=True).all()
    user_ids = [user.id for user in demo_users]
    demo_resume_paths = [
        user.profile.resume_path for user in demo_users
        if user.profile and user.profile.resume_path and os.path.basename(user.profile.resume_path).startswith("demo_")
    ]
    job_ids = [job.id for job in Job.query.filter_by(is_demo=True).all()]
    application_ids = [application.id for application in Application.query.filter(Application.job_id.in_(job_ids)).all()] if job_ids else []
    interview_ids = [interview.id for interview in Interview.query.filter(Interview.application_id.in_(application_ids)).all()] if application_ids else []
    if interview_ids:
        InterviewAnswer.query.filter(InterviewAnswer.interview_id.in_(interview_ids)).delete(synchronize_session=False)
    if application_ids:
        Interview.query.filter(Interview.id.in_(interview_ids)).delete(synchronize_session=False)
        Application.query.filter(Application.id.in_(application_ids)).delete(synchronize_session=False)
    if user_ids:
        SavedJob.query.filter(SavedJob.candidate_id.in_(user_ids)).delete(synchronize_session=False)
        ChatMessage.query.filter(ChatMessage.user_id.in_(user_ids)).delete(synchronize_session=False)
        Notification.query.filter(Notification.user_id.in_(user_ids)).delete(synchronize_session=False)
        ActivityLog.query.filter(ActivityLog.actor_id.in_(user_ids)).delete(synchronize_session=False)
    EmailLog.query.filter_by(is_demo=True).delete(synchronize_session=False)
    if job_ids:
        Job.query.filter(Job.id.in_(job_ids)).delete(synchronize_session=False)
    for user in demo_users:
        db.session.delete(user)
    db.session.commit()
    for path in demo_resume_paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def seed_demo():
    if User.query.filter_by(email="candidate1@example.com").first():
        return
    hr = User(name="Demo HR", email="hr@example.com", role="hr", is_demo=True)
    hr.set_password("DemoPass123!")
    db.session.add(hr)
    db.session.flush()
    jobs_data = [
        ("Software Engineer", "Northstar Labs", "Backend APIs, Python, Flask, SQL, testing, and scalable services.", "Python, Flask, SQL, APIs, testing"),
        ("Data Analyst", "BrightPath", "Analyze product metrics, build dashboards, and communicate insights.", "SQL, Python, data analysis, statistics"),
        ("ML Engineer", "Orbit AI", "Develop and evaluate machine-learning and NLP applications.", "Python, machine learning, NLP, scikit-learn"),
        ("Frontend Developer", "PixelWorks", "Build accessible, responsive web applications and interfaces.", "JavaScript, HTML, CSS, accessibility"),
        ("Backend Developer", "Harbor Systems", "Build secure web services, database-backed applications, and APIs.", "Python, Flask, MySQL, APIs, security"),
        ("Product Manager", "Common Ground", "Define product priorities and evaluate customer-facing experiments.", "Product, analytics, communication, research"),
    ]
    jobs = []
    for title, company, description, skills in jobs_data:
        job = Job(hr=hr, title=title, company=company, location="Remote", description=description, required_skills=skills, is_demo=True)
        db.session.add(job)
        jobs.append(job)
    db.session.flush()
    skills_pool = [
        "Python, Flask, SQL, APIs, Git", "Python, SQL, data analysis, statistics",
        "Python, machine learning, NLP, scikit-learn", "JavaScript, HTML, CSS, React",
        "Python, Flask, MySQL, Docker", "Product, analytics, communication, research",
    ]
    demo_applications = []
    for index in range(12):
        skillset = skills_pool[index % len(skills_pool)]
        candidate = User(
            name=f"Demo Candidate {index + 1}",
            email=f"candidate{index + 1}@example.com",
            role="candidate",
            is_demo=True,
        )
        candidate.set_password("DemoPass123!")
        candidate.profile = CandidateProfile(
            skills=skillset,
            education="BSc Computer Science (demo profile)",
            projects=f"Portfolio project {index + 1}: built and documented a practical application.",
            experience="Final-year project work and internship experience (sample data).",
            resume_text=f"Sample demo resume. Skills: {skillset}. Projects: portfolio project {index + 1}.",
            career_goal="Build a career in technology",
        )
        db.session.add(candidate)
        db.session.flush()
        resume_path = os.path.join(current_app.config["UPLOAD_FOLDER"], f"demo_{candidate.id}.docx")
        resume = Document()
        resume.add_paragraph(candidate.name)
        resume.add_paragraph(candidate.email)
        resume.add_heading("Skills", level=1)
        resume.add_paragraph(skillset)
        resume.add_heading("Education", level=1)
        resume.add_paragraph("BSc Computer Science (sample data)")
        resume.add_heading("Experience", level=1)
        resume.add_paragraph("Final-year project work and internship experience (sample data).")
        resume.add_heading("Projects", level=1)
        resume.add_paragraph(candidate.profile.projects)
        resume.save(resume_path)
        candidate.profile.resume_path = resume_path
        job = jobs[index % len(jobs)]
        score = compare_profile_to_job(candidate.profile, job)["score"]
        application = Application(candidate_id=candidate.id, job_id=job.id, status="Applied", match_score=score)
        db.session.add(application)
        demo_applications.append(application)
    db.session.flush()

    question_ids = [question.id for question in Question.query.order_by(Question.id).all()]
    for index, application in enumerate(demo_applications[:6]):
        first_ids = question_ids[index:index + 5]
        second_ids = [question_id for question_id in question_ids if question_id not in first_ids][:5]
        for round_number, selected_ids in ((1, first_ids), (2, second_ids)):
            interview = Interview(
                application_id=application.id,
                round_number=round_number,
                question_ids=selected_ids,
                submitted=True,
                score=0,
                feedback="Sample demo report. Local rubric feedback is not a validated hiring assessment.",
            )
            db.session.add(interview)
            db.session.flush()
            scores = []
            for question_id in selected_ids:
                question = db.session.get(Question, question_id)
                answer = "First I clarify the goal because it affects the approach. For example, I would test the main cases and explain the trade-offs before improving the result."
                score, feedback = evaluate_answer(answer)
                scores.append(score)
                db.session.add(InterviewAnswer(
                    interview_id=interview.id, question_id=question.id,
                    answer_text=answer, score=score, feedback=feedback,
                ))
            interview.score = round(sum(scores) / len(scores), 1) if scores else 0
        application.status = "Interview 2 completed"

    for index in range(3):
        candidate = demo_applications[index].candidate
        db.session.add(EmailLog(
            recipient=candidate.email,
            subject="Sample demo interview update",
            status="demo",
            detail="Sample email record only; no message was sent.",
            is_demo=True,
        ))
    db.session.commit()
