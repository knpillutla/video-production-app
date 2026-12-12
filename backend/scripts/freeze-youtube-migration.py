from pathlib import Path
from sqlalchemy.schema import CreateTable,CreateIndex
from sqlalchemy.dialects import postgresql
from musicstudio.models import Base
p=Path('migrations/versions/0010_youtube.py');s=p.read_text();a=s.index('    for name in ["youtube_packages", "youtube_clips"]:');b=s.index('\n\ndef downgrade():',a)
header=s[:s.index('def upgrade():')].replace('from musicstudio.models import Base\n','')
statements=[]
for name in ['youtube_channels','youtube_packages','youtube_clips','youtube_releases','youtube_analytics']:
    table=Base.metadata.tables[name]
    statements.append(str(CreateTable(table).compile(dialect=postgresql.dialect())))
    statements.extend(str(CreateIndex(index).compile(dialect=postgresql.dialect())) for index in sorted(table.indexes,key=lambda i:i.name))
p.write_text(header+'def upgrade():\n'+''.join('    op.execute('+repr(sql)+')\n' for sql in statements)+s[a:b]+s[b:].replace('Base.metadata.tables[name].drop(bind=op.get_bind(), checkfirst=False)','op.drop_table(name)'))
print('Froze the migration table and index definitions independently of future models.')
