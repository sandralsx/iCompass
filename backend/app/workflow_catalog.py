"""Stable selection IDs. University identities are not admissions snapshots."""

CATALOG = {
    "countries": [
        {"id": x, "label": y, "aliases": a}
        for x, y, a in [
            ("US", "美国", ["USA", "United States"]),
            ("CA", "加拿大", ["Canada"]),
            ("GB", "英国", ["UK", "United Kingdom"]),
            ("HK", "中国香港", ["Hong Kong"]),
            ("MO", "中国澳门", ["Macao", "Macau"]),
            ("SG", "新加坡", ["Singapore"]),
            ("AU", "澳大利亚", ["Australia"]),
            ("DE", "德国", ["Germany"]),
            ("NL", "荷兰", ["Netherlands"]),
            ("OTHER", "其他地区", []),
            ("UNDECIDED", "未确定", []),
        ]
    ],
    "fields": [
        {"id": x, "label": y, "children": c}
        for x, y, c in [
            (
                "computing",
                "计算机与数据",
                ["计算机科学", "软件工程", "数据科学", "人工智能", "人机交互"],
            ),
            ("engineering", "工程与技术", ["电子工程", "机械工程", "土木工程", "能源"]),
            ("business", "商科与管理", ["金融", "管理", "商业分析", "市场营销"]),
            ("social", "人文与社会科学", ["经济学", "教育", "公共政策", "传播"]),
            ("science", "自然与生命科学", ["数学", "物理", "生物", "公共卫生"]),
            ("design", "艺术与设计", ["交互设计", "建筑", "作品集方向"]),
            ("custom", "自定义方向", []),
            ("undecided", "未确定", []),
        ]
    ],
    "degrees": [{"id": "masters", "label": "硕士"}],
    "goals": [
        {"id": "employment", "label": "就业"},
        {"id": "research", "label": "科研 / 博士准备"},
        {"id": "change_field", "label": "转专业"},
        {"id": "exploration", "label": "探索兴趣"},
    ],
    "exam_statuses": [
        "not_provided",
        "unknown",
        "none",
        "preparing",
        "booked",
        "awaiting_result",
        "has_value",
    ],
    "material_statuses": [
        "not_provided",
        "unknown",
        "none",
        "preparing",
        "prepared",
        "not_applicable",
    ],
    "document_types": [
        "CV",
        "SOP",
        "PS",
        "short_answer",
        "supplemental_essay",
        "video_script",
        "academic_letter",
        "professional_letter",
        "other",
    ],
    "candidate_statuses": ["candidate", "comparing", "applying", "backup", "excluded"],
}
UNIVERSITIES = [
    {
        "id": "cmu",
        "name": "Carnegie Mellon University",
        "country": "US",
        "city": "Pittsburgh",
        "domain": "cmu.edu",
    },
    {
        "id": "berkeley",
        "name": "University of California, Berkeley",
        "country": "US",
        "city": "Berkeley",
        "domain": "berkeley.edu",
    },
    {
        "id": "stanford",
        "name": "Stanford University",
        "country": "US",
        "city": "Stanford",
        "domain": "stanford.edu",
    },
    {
        "id": "imperial",
        "name": "Imperial College London",
        "country": "GB",
        "city": "London",
        "domain": "imperial.ac.uk",
    },
    {
        "id": "ucl",
        "name": "University College London",
        "country": "GB",
        "city": "London",
        "domain": "ucl.ac.uk",
    },
    {
        "id": "utoronto",
        "name": "University of Toronto",
        "country": "CA",
        "city": "Toronto",
        "domain": "utoronto.ca",
    },
    {
        "id": "ubc",
        "name": "University of British Columbia",
        "country": "CA",
        "city": "Vancouver",
        "domain": "ubc.ca",
    },
    {
        "id": "nus",
        "name": "National University of Singapore",
        "country": "SG",
        "city": "Singapore",
        "domain": "nus.edu.sg",
    },
    {
        "id": "hkust",
        "name": "The Hong Kong University of Science and Technology",
        "country": "HK",
        "city": "Hong Kong",
        "domain": "hkust.edu.hk",
    },
    {
        "id": "unimelb",
        "name": "University of Melbourne",
        "country": "AU",
        "city": "Melbourne",
        "domain": "unimelb.edu.au",
    },
]
GROUPS = {
    "identity": {
        "label": "身份与地点",
        "fields": [
            "university",
            "title",
            "degree",
            "department",
            "country",
            "city",
            "campus",
            "study_mode",
            "attendance",
            "official_url",
        ],
    },
    "curriculum": {
        "label": "课程与培养",
        "fields": [
            "overview",
            "credits",
            "core_courses",
            "electives",
            "capstone",
            "thesis",
            "internship",
            "learning_outcomes",
        ],
    },
    "requirements": {
        "label": "语言、学历与先修",
        "fields": [
            "academic",
            "prerequisites",
            "language",
            "standardized_tests",
            "location_eligibility",
        ],
    },
    "materials": {
        "label": "成绩认证与申请材料",
        "fields": [
            "transcripts",
            "credential_evaluation",
            "recommendations",
            "documents",
            "interview",
        ],
    },
    "time_cost": {
        "label": "时间与费用",
        "fields": ["intakes", "duration", "deadlines", "tuition", "application_fee", "other_costs"],
    },
}
