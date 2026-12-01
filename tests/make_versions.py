import sys; OUT=sys.argv[1] if len(sys.argv)>1 else "vb"
import hashlib, io, tarfile, time
from docx import Document
base = ("Cooling cooked foods safely is a critical control point. Cool TCS foods from 135F to 70F within two hours "
        "and from 70F to 41F within the next four hours. Use ice baths, ice wands, shallow pans and blast chillers. "
        "Stir frequently and record temperatures on the cooling log. Never cool large stockpots at room temperature. "
        "Label and date all containers and store them on upper shelves to avoid cross contamination of ready to eat foods.")
v2 = base.replace("blast chillers", "blast chillers or walk-in coolers") + " Review the cooling log daily with the chef."
other = ("Plated desserts combine a main component, a sauce, a crunchy element and a garnish. Consider color, height, "
         "texture and temperature contrast. A quenelle of sorbet with a tuile and creme anglaise is a classic composition "
         "that shows balance and restraint on the plate for restaurant service.")
def docx(t):
    d=Document(); d.add_paragraph(t); b=io.BytesIO(); d.save(b); return b.getvalue()
def mbz(fname, short, date, files):
    members={}; fx=['<files>']
    for i,(name,data) in enumerate(files):
        h=hashlib.sha1(data).hexdigest(); members[f"files/{h[:2]}/{h}"]=data
        fx.append(f"<file id='{i}'><contenthash>{h}</contenthash><contextid>501</contextid><component>mod_resource</component><filearea>content</filearea><itemid>0</itemid><filepath>/</filepath><filename>{name}</filename><filesize>{len(data)}</filesize></file>")
    fx.append('</files>'); members["files.xml"]="".join(fx).encode()
    members["moodle_backup.xml"]=f"<moodle_backup><information><backup_date>{date}</backup_date><original_course_fullname>{short} full</original_course_fullname><original_course_shortname>{short}</original_course_shortname><contents><activities><activity><moduleid>11</moduleid><sectionid>1</sectionid><modulename>resource</modulename><title>Readings</title><directory>activities/resource_11</directory></activity></activities><sections><section><sectionid>1</sectionid><title>Week 2</title></section></sections></contents></information></moodle_backup>".encode()
    members["activities/resource_11/resource.xml"]=b'<activity id="1" moduleid="11" modulename="resource" contextid="501"><resource><name>Roasted Red Pepper Compote</name><displayoptions>a:1:{s:10:&quot;printintro&quot;;i:1;}</displayoptions></resource></activity>'
    with tarfile.open(fname,"w:gz") as t:
        for n,d in members.items():
            ti=tarfile.TarInfo(n); ti.size=len(d); t.addfile(ti, io.BytesIO(d))
now=int(time.time())
mbz(OUT+"/a_2017.mbz","CA120_2017", now-86400*3000, [("Cooling_Lecture.docx", docx(base)), ("plating.docx", docx(other))])
mbz(OUT+"/b_2019.mbz","CA120_2019", now-86400*2200, [("Cooling_Lecture.docx", docx(base))])
mbz(OUT+"/c_2023.mbz","CA120_2023", now-86400*900,  [("Cooling Lecture v2.docx", docx(v2))])
