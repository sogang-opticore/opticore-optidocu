from pathlib import Path
out=Path(__file__).parent
prev=out.parent/'round09-current'
s=(prev/'windows.py').read_text().replace('v1.2/validation','v1.2/dev').replace("for name, preserve in [('raw',False),('row',True)]:","for length in (250,600):\n    name,preserve=str(length),True")
# Keep the existing loop indentation.
s=s.replace('    name,preserve=str(length),True','    name,preserve=str(length),True').replace('start + 400','start + length')
(out/'windows.py').write_text(s)
(out/'settings.json').write_bytes((prev/'settings.json').read_bytes())
