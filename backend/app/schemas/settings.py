from pydantic import BaseModel, Field

ROLE_KEYS = [
    "counselor",
    "supervisor",
    "examiner",
    "collector",
    "organizer",
    "knowledge",
    "grader",
    "tutor",
    "web_exam",
    "question",
    "video",
    "deck",
]

ROLE_LABELS = {
    "counselor": "辅导员",
    "supervisor": "学习督导",
    "examiner": "出卷老师",
    "collector": "资料搜集",
    "organizer": "资料整理",
    "knowledge": "知识点整理",
    "grader": "改卷老师",
    "tutor": "问答老师",
    "web_exam": "AI 网上选题",
    "question": "题目抽取",
    "video": "视频笔记",
    "deck": "知识演示",
    "paper": "纸卷批改",
    "vision": "图片识题",
    "deepseek_harness": "DeepSeek Harness",
}


class RoleModelConfig(BaseModel):
    model: str = ""
    temperature: float = 0.3
    max_tokens: int = 0
    top_p: float = 0.0
    api_base: str = ""
    api_key: str = ""
    clear_api_key: bool = False


class RoleModelConfigPublic(BaseModel):
    model: str = ""
    temperature: float = 0.3
    max_tokens: int = 0
    top_p: float = 0.0
    api_base: str = ""
    api_key: str = ""
    api_key_set: bool = False


class LlmSettings(BaseModel):
    api_base: str = ""
    api_key: str = ""
    default_model: str = ""
    embedding_model: str = ""
    embedding_api_base: str = ""
    embedding_api_key: str = ""
    asr_model: str = ""
    asr_api_base: str = ""
    asr_api_key: str = ""
    vision_model: str = ""
    vision_api_base: str = ""
    vision_api_key: str = ""
    deepseek_api_base: str = ""
    deepseek_api_key: str = ""
    dsh_api_base: str = ""
    dsh_api_key: str = ""
    dsh_model: str = ""
    input_price_per_m: float = 0.0
    output_price_per_m: float = 0.0
    billing: dict = Field(default_factory=dict)
    roles: dict[str, RoleModelConfig] = Field(default_factory=dict)


class LlmSettingsPublic(BaseModel):
    api_base: str = ""
    api_key: str = ""
    api_key_set: bool = False
    default_model: str = ""
    embedding_model: str = ""
    embedding_api_base: str = ""
    embedding_api_key: str = ""
    embedding_api_key_set: bool = False
    asr_model: str = ""
    asr_api_base: str = ""
    asr_api_key: str = ""
    asr_api_key_set: bool = False
    vision_model: str = ""
    vision_api_base: str = ""
    vision_api_key: str = ""
    vision_api_key_set: bool = False
    deepseek_api_base: str = ""
    deepseek_api_key: str = ""
    deepseek_api_key_set: bool = False
    dsh_api_base: str = ""
    dsh_api_key: str = ""
    dsh_api_key_set: bool = False
    dsh_model: str = ""
    input_price_per_m: float = 0.0
    output_price_per_m: float = 0.0
    billing: dict = Field(default_factory=dict)
    roles: dict[str, RoleModelConfigPublic] = Field(default_factory=dict)


class ProfileSettings(BaseModel):
    name: str = "同学"
    target_exam: str = "国考"
    exam_date: str = ""
    daily_minutes: int = 120


class ServerStatus(BaseModel):
    llm_configured: bool
    database: str
    app_version: str = "0.1.0"
    mock_mode: bool = False


class ChatSettings(BaseModel):
    single_assistant: bool


class SettingsBundle(BaseModel):
    llm: LlmSettingsPublic
    profile: ProfileSettings
    server: ServerStatus
    chat: ChatSettings


class SettingsUpdate(BaseModel):
    llm: LlmSettings
    profile: ProfileSettings
