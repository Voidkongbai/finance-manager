"""公开清单打包：源码、精确锁、文档、合成测试证据及发行包；永不打包运行数据。"""
import hashlib,json
from pathlib import Path
import zipfile
ROOT=Path(__file__).resolve().parent.parent
patterns={
 'backend':['pyproject.toml','MANIFEST.in','requirements*.lock','src/finance_manager/*.py','src/finance_manager/static/index.html','src/finance_manager/static/assets/*','src/finance_manager/static/apidocs/*','tests/*.py'],
 'frontend':['package.json','package-lock.json','.prettierrc.json','tsconfig.json','vite.config.ts','index.html','src/**/*.ts','src/**/*.vue','src/**/*.css','tests/*.ts'],
 'scripts':['*.py','*.js','*.sh'],
 'deploy':['Dockerfile','Dockerfile.dockerignore','.dockerignore','.env.example','compose.yaml'],
 'docs':['**/*.md','**/*.sql','**/*.json','screenshots/*.png'],
 'examples':['*.xlsx'],
 'artifacts/reports':['**/*.json','**/*.xml'],
 'artifacts/releases':['*.whl','*.tar.gz'],
}
paths=[ROOT/'README.md',ROOT/'.gitignore']
for folder,globs in patterns.items():
 for pattern in globs:paths.extend((ROOT/folder).glob(pattern))
paths=sorted({p for p in paths if p.is_file() and p.name!='delivery-manifest.json' and not any(part in ('node_modules','__pycache__','.demo','runtime','.auth-review') for part in p.relative_to(ROOT).parts)})
for p in paths:
 name=str(p.relative_to(ROOT))
 if p.suffix in ('.sqlite','.sqlite3','.db','.key','.pem') or 'credentials' in p.name or p.name=='.env':raise RuntimeError('公开清单包含敏感类型，停止打包')
manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
report=ROOT/'artifacts/reports/auth/delivery-manifest.json';report.parent.mkdir(parents=True,exist_ok=True)
report.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
output=ROOT/'artifacts/releases/finance-manager-0.2.0.zip';output.parent.mkdir(parents=True,exist_ok=True)
with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
 for p in paths:archive.write(p,'finance-manager/'+str(p.relative_to(ROOT)))
 archive.write(report,'finance-manager/artifacts/reports/auth/delivery-manifest.json')
print(json.dumps({'archive':str(output),'files':len(paths)+1,'bytes':output.stat().st_size},ensure_ascii=False))
