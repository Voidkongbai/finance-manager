"""按公开交付清单打包，排除凭据、数据库、环境与构建缓存。"""
import hashlib
import json
from pathlib import Path
import zipfile

root = Path(__file__).resolve().parent.parent
names = ['.dockerignore', '.env.example', '.gitignore', 'Dockerfile', 'compose.yaml',
         'pyproject.toml', 'MANIFEST.in', 'README.md', 'REQUIREMENTS.md',
         'requirements.lock', 'requirements-test.lock', 'test-results.xml',
         'review-test-results.xml', 'smoke-validation.json', 'docker-review-results.json',
         'UI_REQUIREMENTS.md', 'ui-test-results.xml', 'ui-review-test-results.xml', 'ui-browser-results.json', 'ui-smoke-validation.json']
for folder, patterns in {'finance_manager': ['*.py', 'static/*.html', 'static/*.css', 'static/*.js'], 'tests': ['*.py'], 'scripts': ['*.py', '*.js'],
                         'docs': ['*.md', '*.json', '*.sql', 'screenshots/*.png'], 'examples': ['*.xlsx'],
                         'dist': ['*.whl', '*.tar.gz']}.items():
    for pattern in patterns:
        names.extend(str(path.relative_to(root)) for path in (root / folder).glob(pattern))
paths = sorted({name for name in names if (root / name).is_file()})
manifest = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in paths}
(root / 'DELIVERY-MANIFEST.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
output = root / 'finance-manager-delivery.zip'
with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
    for name in [*paths, 'DELIVERY-MANIFEST.json']:
        archive.write(root / name, 'finance-manager/' + name)
print(json.dumps({'archive': str(output), 'files': len(paths) + 1, 'bytes': output.stat().st_size}, ensure_ascii=False))
