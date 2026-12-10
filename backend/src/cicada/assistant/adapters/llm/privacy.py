"""``PrivacyJudge`` 的实现：``fast`` 角色的结构化输出，判断联网搜索词里有没有个人隐私。

号码类（手机号、身份证号等）已经由 ``domain.privacy`` 的规则识别，这里管没有固定格式的：人名加病情、
家庭住址、收入、私人关系等。模型给出的片段必须原样出现在搜索词里，否则丢掉。
"""

from pydantic import BaseModel, Field

from cicada.assistant.app.ports import PrivacyCheckFailed
from cicada.assistant.domain.model import ConversationId
from cicada.assistant.domain.privacy import SensitiveItem, merge_items
from cicada.platform.llm import (
    CallContext,
    ChatRequest,
    LLMError,
    ModelRouter,
    SystemMessage,
    UserMessage,
)

PURPOSE = "assistant.privacy"
MAX_OUTPUT_TOKENS = 512
KIND_MAX_CHARS = 12
PRIVACY_PROMPT = """你负责在联网搜索之前检查搜索词，防止用户的个人隐私被发到网上。找出搜索词里能对应到具体某个人（用户本人、家人、朋友、同事等普通人）的隐私信息。

算隐私（要找出来）：
- 普通人的真实姓名，和他的病情、用药、住址、收入、债务、工作单位、行程、家庭关系等任何个人情况一起出现时，把姓名和那部分都找出来；
- 具体到门牌、小区楼栋的家庭住址；
- 收入、存款、负债、账号、密码；
- 病历、诊断、用药和具体某个人联系在一起；
- 身份证、手机号、银行卡这类号码（规则已经查过，漏网的也找出来）。

不算（不要找）：
- 公众人物、公司、品牌、产品、公共场所、景点、城市、学校、医院名称；
- 天气、新闻、价格、营业时间、政策、百科知识；
- 不指向具体某个人的一般性问题，例如「糖尿病 饮食」「高血压 用药注意」「合肥 二手房 价格」。

items 里每一项的 text 必须是搜索词里原样出现的连续片段，kind 用不超过 6 个字的中文说明类别（如「姓名+病情」「家庭住址」「收入」）。没有隐私时输出空数组。"""


class PrivacyItemOut(BaseModel):
    """一处隐私。"""

    text: str = Field(min_length=1, max_length=120)
    kind: str = Field(min_length=1, max_length=20)


class PrivacyOut(BaseModel):
    """模型输出。"""

    items: list[PrivacyItemOut] = Field(default_factory=list, max_length=10)

    @classmethod
    def json_example(cls) -> dict[str, object]:
        """提示词里的示例（对应搜索词「张伟 糖尿病 用药」）。"""
        return {
            "items": [
                {"text": "张伟", "kind": "姓名+病情"},
                {"text": "糖尿病", "kind": "姓名+病情"},
            ]
        }


class RouterPrivacyJudge:
    """``fast`` 角色判断搜索词里的隐私（照常记入 ``llm_calls``）。"""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    async def find(self, text: str, conversation_id: ConversationId) -> list[SensitiveItem]:
        """返回搜索词里的隐私片段。

        Raises:
            PrivacyCheckFailed: 模型调用失败或输出不合格。
        """
        request = ChatRequest(
            messages=(
                SystemMessage(content=PRIVACY_PROMPT),
                UserMessage(content=f"搜索词：{text}"),
            ),
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        context = CallContext(purpose=PURPOSE, conversation_id=conversation_id)
        try:
            out = await self._router.chat("fast").structured(request, PrivacyOut, context)
        except LLMError as err:
            raise PrivacyCheckFailed(str(err)) from err
        items = (
            SensitiveItem(item.text.strip(), item.kind.strip()[:KIND_MAX_CHARS])
            for item in out.items
            if item.text.strip() and item.text.strip() in text
        )
        return merge_items(items)
