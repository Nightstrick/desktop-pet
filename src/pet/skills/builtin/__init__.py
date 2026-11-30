"""内置技能的统一入口。

只要有人 import pet.skills.builtin，这里面的所有技能文件就会被顺带加载一遍，
从而触发每个函数头上的 @skill 装饰器，自动登记进 REGISTRY 花名册。
"""
from pet.skills.builtin import system  # noqa: F401  (导入只是为了触发 @skill 注册，别报"未使用"警告)
from pet.skills.builtin import timer   # noqa: F401
