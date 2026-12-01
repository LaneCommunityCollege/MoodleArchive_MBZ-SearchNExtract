import sys; OUT=sys.argv[1] if len(sys.argv)>1 else "backups"
import hashlib, io, json, tarfile, zipfile, time
from docx import Document
from pptx import Presentation
from pptx.util import Inches
from reportlab.pdfgen import canvas

def b_docx():
    d = Document(); d.add_paragraph("Cooling procedures: cool TCS foods from 135F to 70F within two hours.")
    bio = io.BytesIO(); d.save(bio); return bio.getvalue()
def b_pptx():
    p = Presentation(); s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "Plated Desserts: Composition"
    s.placeholders[1].text = "Quenelle of chantilly, tuile, crème anglaise"
    s.notes_slide.notes_text_frame.text = "Demo the sauce swoosh before service."
    bio = io.BytesIO(); p.save(bio); return bio.getvalue()
def b_pdf():
    bio = io.BytesIO(); c = canvas.Canvas(bio); c.drawString(72,720,"HACCP plan: identify critical control points and the temperature danger zone."); c.save(); return bio.getvalue()
def b_h5p():
    bio = io.BytesIO()
    with zipfile.ZipFile(bio,"w") as z:
        z.writestr("h5p.json", json.dumps({"title":"Handwashing quiz","mainLibrary":"H5P.MultiChoice"}))
        z.writestr("content/content.json", json.dumps({"question":"<p>How long should you scrub when handwashing?</p>","answers":[{"text":"<div>20 seconds</div>","correct":True}]}))
    return bio.getvalue()
def b_ole():
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00"*50 + "Sanitizer concentration test strips".encode("utf-16-le") + b"\x00"*50
png = b"\x89PNG\r\n\x1a\n" + b"\x00"*40

blobs = {"Week3_cooling.docx": b_docx(), "desserts.pptx": b_pptx(), "HACCP.pdf": b_pdf(),
         "handwash.h5p": b_h5p(), "scan0001.dat": b_docx().replace(b"",b""), "old_sanitation.doc": b_ole(), "photo.png": png}
# misleading name: scan0001.dat is really docx but give different content so different hash
d = Document(); d.add_paragraph("Allergen cross-contact and FIFO rotation in walk-in coolers."); bio=io.BytesIO(); d.save(bio); blobs["scan0001.dat"]=bio.getvalue()

files_xml = ['<?xml version="1.0"?><files>']
members = {}
ctx = {"HACCP.pdf":"501","Week3_cooling.docx":"501","desserts.pptx":"502","scan0001.dat":"502","old_sanitation.doc":"501","photo.png":"502"}
for i,(name,data) in enumerate(blobs.items()):
    h = hashlib.sha1(data).hexdigest()
    members[f"files/{h[:2]}/{h}"] = data
    comp, area, item, c = ("contentbank","public","77","100") if name.endswith(".h5p") else ("mod_resource","content","0",ctx[name])
    files_xml.append(f"<file id='{i}'><contenthash>{h}</contenthash><contextid>{c}</contextid><component>{comp}</component><filearea>{area}</filearea><itemid>{item}</itemid><filepath>/</filepath><filename>{name}</filename><filesize>{len(data)}</filesize><mimetype>x</mimetype></file>")
files_xml.append("<file id='99'><contenthash>da39a3ee5e6b4b0d3255bfef95601890afd80709</contenthash><contextid>501</contextid><component>mod_resource</component><filearea>content</filearea><itemid>0</itemid><filepath>/</filepath><filename>.</filename><filesize>0</filesize></file></files>")
members["files.xml"] = "".join(files_xml).encode()

members["moodle_backup.xml"] = f"""<?xml version="1.0"?><moodle_backup><information><moodle_release>4.1.2</moodle_release><backup_date>{int(time.time())-86400*900}</backup_date>
<original_course_fullname>CA 101 Sanitation and Safety</original_course_fullname><original_course_shortname>CA101_F23</original_course_shortname>
<contents><activities>
<activity><moduleid>11</moduleid><sectionid>1</sectionid><modulename>resource</modulename><title>Week 3 Readings</title><directory>activities/resource_11</directory></activity>
<activity><moduleid>12</moduleid><sectionid>2</sectionid><modulename>resource</modulename><title>Dessert Lab Slides</title><directory>activities/resource_12</directory></activity>
<activity><moduleid>13</moduleid><sectionid>1</sectionid><modulename>page</modulename><title>Thermometer Calibration</title><directory>activities/page_13</directory></activity>
</activities><sections><section><sectionid>1</sectionid><title>Week 3: Temperature Control</title><directory>sections/section_1</directory></section>
<section><sectionid>2</sectionid><title>Week 8: Plated Desserts</title><directory>sections/section_2</directory></section></sections></contents></information></moodle_backup>""".encode()
members["activities/resource_11/resource.xml"] = b'<activity id="1" moduleid="11" modulename="resource" contextid="501"><resource id="1"><name>Week 3 Readings</name><intro>&lt;p&gt;Read before lab.&lt;/p&gt;</intro></resource></activity>'
members["activities/resource_12/resource.xml"] = b'<activity id="2" moduleid="12" modulename="resource" contextid="502"><resource id="2"><name>Dessert Lab Slides</name><intro></intro></resource></activity>'
members["activities/page_13/page.xml"] = b'<activity id="3" moduleid="13" modulename="page" contextid="503"><page id="3"><name>Thermometer Calibration</name><content>&lt;p&gt;Use the &lt;b&gt;ice-point method&lt;/b&gt; to calibrate a probe thermometer to 32F.&lt;/p&gt;</content><timemodified>1690000000</timemodified></page></activity>'
members["activities/page_13/grades.xml"] = b'<grades><x>should be ignored temperature</x></grades>'
members["sections/section_1/section.xml"] = b'<section id="1"><number>1</number><name>$@NULL@$</name><summary>&lt;p&gt;Temperature danger zone and cooling.&lt;/p&gt;</summary></section>'
members["course/course.xml"] = b'<course id="5" contextid="100"><fullname>CA 101 Sanitation and Safety</fullname><summary>&lt;p&gt;Introductory food safety and sanitation.&lt;/p&gt;</summary></course>'
members["course/contentbank.xml"] = b'<contents><content id="77"><name>Handwashing Check</name><contenttype>contenttype_h5p</contenttype></content></contents>'
members["questions.xml"] = b'<question_categories><question_category id="1"><name>Food safety quiz bank</name><questions><question id="9"><name>Danger zone range</name><questiontext>&lt;p&gt;What is the temperature danger zone?&lt;/p&gt;</questiontext><qtype>multichoice</qtype><answers><answer id="1"><answertext>41F to 135F</answertext></answer></answers></question></questions></question_category></question_categories>'

with tarfile.open(OUT+"/backup-moodle2-course-5-ca101_f23.mbz","w:gz") as t:
    for name, data in members.items():
        ti = tarfile.TarInfo(name); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
# second backup: same course next term, zip format, shares the pptx (dedupe test)
with zipfile.ZipFile(OUT+"/backup-moodle2-course-6-ca101_w24.mbz","w") as z:
    for name, data in members.items():
        if name == "moodle_backup.xml": data = data.replace(b"CA101_F23", b"CA101_W24")
        z.writestr(name, data)
# empty course
with tarfile.open(OUT+"/backup-moodle2-course-7-empty.mbz","w:gz") as t:
    data = b'<moodle_backup><information><original_course_fullname>Empty</original_course_fullname><original_course_shortname>EMPTY</original_course_shortname><contents/></information></moodle_backup>'
    ti = tarfile.TarInfo("moodle_backup.xml"); ti.size=len(data); t.addfile(ti, io.BytesIO(data))
