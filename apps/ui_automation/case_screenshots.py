"""UI 用例失败截图的文件存储和清理。"""

import logging
from datetime import datetime
from io import BytesIO
from uuid import uuid4

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from PIL import Image

logger = logging.getLogger(__name__)
SCREENSHOT_DIR = 'ui-automation/screenshots'


def capture_failure_screenshot(capture_png, execution_id, description, *, step_number=None):
    """保留报告的截图字段，只把文件 URL 和描述写入执行记录。"""
    screenshot = {'url': None, 'description': description, 'step_number': step_number,
                  'timestamp': datetime.now().isoformat()}
    try:
        content = capture_png()
        if not content.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('浏览器未返回有效的 PNG 截图')
        extension = 'png'
        # WebP 无损压缩保留文字清晰度。优先快速编码，且只采用更小的结果。
        try:
            with Image.open(BytesIO(content)) as image, BytesIO() as encoded:
                image.save(encoded, format='WEBP', lossless=True, method=0)
                if encoded.tell() < len(content):
                    content = encoded.getvalue()
                    extension = 'webp'
        except (OSError, ValueError, KeyError):
            # 当前 Pillow 构建无法编码 WebP 时仍可保存浏览器返回的 PNG。
            logger.debug('UI 截图无法压缩为 WebP，保留 PNG', exc_info=True)

        directory = f'{SCREENSHOT_DIR}/{execution_id or "untracked"}'
        name = default_storage.save(f'{directory}/{uuid4().hex}.{extension}', ContentFile(content))
        screenshot['url'] = default_storage.url(name)
    except Exception as exc:
        logger.warning('UI 失败截图保存失败 execution_id=%s', execution_id, exc_info=True)
        screenshot['error'] = str(exc)
    return screenshot


def remove_case_screenshots(sender, instance, using, **kwargs):
    """执行记录提交删除后清理文件，也覆盖级联删除和历史清理。"""
    execution_id = instance.pk

    def remove():
        # 历史报告仍引用旧目录，删除执行记录时也要清理其中的截图。
        for root in (SCREENSHOT_DIR, 'ui-case-screenshots'):
            directory = f'{root}/{execution_id}'
            try:
                _, files = default_storage.listdir(directory)
                for name in files:
                    default_storage.delete(f'{directory}/{name}')
                default_storage.delete(directory)
            except FileNotFoundError:
                pass
            except Exception:
                logger.warning('UI 用例截图清理失败 directory=%s', directory, exc_info=True)

    transaction.on_commit(remove, using=using)
