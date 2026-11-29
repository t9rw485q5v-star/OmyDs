import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from omyds import security
from omyds.vision import describe_image


class ImageInputTests(unittest.TestCase):
    def test_named_model_receives_only_question_and_selected_image(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(security, 'ALLOWED_ROOT', Path(tmp)):
            data = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jZQAAAABJRU5ErkJggg==')
            Path(tmp, 'sample.png').write_bytes(data)
            client = Mock()
            request = client.with_options.return_value.chat.completions.create
            request.return_value.choices = [Mock()]
            request.return_value.choices[0].message.content = '一个像素'
            answer = describe_image(client, {'model': 'chat', 'vision_model': 'vision'}, 'sample.png', '图中有什么？')
            self.assertEqual(answer, '一个像素')
            self.assertEqual(request.call_args.kwargs['model'], 'vision')
            parts = request.call_args.kwargs['messages'][0]['content']
            self.assertEqual(parts[0]['text'], '图中有什么？')
            self.assertEqual(base64.b64decode(parts[1]['image_url']['url'].split(',')[1]), data)
