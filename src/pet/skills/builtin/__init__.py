"""内置技能的统一入口。

只要有人 import pet.skills.builtin，这里面的所有技能文件就会被顺带加载一遍，
从而触发每个函数头上的 @skill 装饰器，自动登记进 REGISTRY 花名册。
"""
"""内置技能汇总入口 —— 把所有内置技能模块在这里集中导入一遍，自动完成 @skill 注册。"""
from pet.skills.builtin import system   # noqa: F401
from pet.skills.builtin import timer    # noqa: F401
from pet.skills.builtin import monitor  # noqa: F401
from pet.skills.builtin import media    # noqa: F401
from pet.skills.builtin import files    # noqa: F401
