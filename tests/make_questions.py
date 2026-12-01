import sys; OUT=sys.argv[1] if len(sys.argv)>1 else "qb"
import hashlib, io, tarfile, time, zipfile
png = b"\x89PNG\r\n\x1a\n" + b"\x00"*60
ph = hashlib.sha1(png).hexdigest()
def q(qid, name, qtype, text, plug):
    return f"""<question id="{qid}"><parent>0</parent><name>{name}</name><questiontext>{text}</questiontext><questiontextformat>1</questiontextformat>
<generalfeedback>&lt;p&gt;Review the HACCP chapter.&lt;/p&gt;</generalfeedback><defaultmark>2.0000000</defaultmark><qtype>{qtype}</qtype>{plug}</question>"""
def ans(aid, text, frac, fb=""):
    return f"<answer id='{aid}'><answertext>{text}</answertext><answerformat>1</answerformat><fraction>{frac}</fraction><feedback>{fb}</feedback></answer>"
mc = q(1,"Danger zone range","multichoice",f"&lt;p&gt;What is the temperature danger zone for TCS foods? &lt;img src=\"@@PLUGINFILE@@/thermo.png\"&gt;&lt;/p&gt;",
  "<plugin_qtype_multichoice_question><answers>"+ans(11,"41F to 135F","1.0000000","Correct - FDA Food Code")+ans(12,"32F to 100F","0.0000000","No")+ans(13,"0F to 41F","0.0000000")+"</answers><multichoice id='1'><single>1</single></multichoice></plugin_qtype_multichoice_question>")
ma = q(2,"Sanitizer types","multichoice","Which are approved sanitizers in a three compartment sink? (HACCP, food code)",
  "<plugin_qtype_multichoice_question><answers>"+ans(21,"Chlorine","0.5000000")+ans(22,"Quaternary ammonium","0.5000000")+ans(23,"Dish soap","-1.0000000")+"</answers><multichoice id='2'><single>0</single></multichoice></plugin_qtype_multichoice_question>")
tf = q(3,"Cooling TCS","truefalse","TCS foods must cool from 135F to 70F within two hours per the food code (HACCP).",
  "<plugin_qtype_truefalse_question><answers>"+ans(31,"True","1.0000000")+ans(32,"False","0.0000000")+"</answers><truefalse><trueanswer>31</trueanswer><falseanswer>32</falseanswer></truefalse></plugin_qtype_truefalse_question>")
sa = q(4,"HACCP acronym","shortanswer","The H in HACCP stands for what word? (critical control point, food code)",
  "<plugin_qtype_shortanswer_question><answers>"+ans(41,"Hazard","1.0000000")+ans(42,"Hazards","0.5000000")+"</answers></plugin_qtype_shortanswer_question>")
nu = q(5,"Reheat temp","numerical","Minimum internal temperature in F for reheating TCS foods for hot holding? (HACCP, danger zone)",
  "<plugin_qtype_numerical_question><answers>"+ans(51,"165","1.0000000")+"</answers><numerical_records><numerical_record id='1'><answer>51</answer><tolerance>1</tolerance></numerical_record></numerical_records></plugin_qtype_numerical_question>")
es = q(6,"Explain HACCP","essay","Explain the seven HACCP principles and the role of a critical control point in the food code.","<plugin_qtype_essay_question/>")
mt = q(7,"Match pathogens","match","Match each pathogen to a common source. (foodborne illness, HACCP)",
  "<plugin_qtype_match_question><matchoptions/><matches><match id='71'><questiontext>Salmonella</questiontext><answertext>Poultry and eggs</answertext></match><match id='72'><questiontext>Norovirus</questiontext><answertext>Ill food handlers</answertext></match><match id='73'><questiontext></questiontext><answertext>Canned goods (distractor)</answertext></match></matches></plugin_qtype_match_question>")
cz = q(8,"Cloze HACCP","multianswer","HACCP {1:SHORTANSWER:=hazard} analysis danger zone food code","")
m3 = f"<question_categories><question_category id='1'><name>Food safety bank</name><questions>{mc}{ma}{tf}{sa}{nu}{es}{mt}{cz}</questions></question_category></question_categories>"
# Moodle 4 layout: nested entries with two versions; latest should win
v1 = q(9,"Handwashing time","multichoice","How long should you scrub hands when handwashing? (food code, HACCP, foodborne)",
  "<plugin_qtype_multichoice_question><answers>"+ans(91,"10 seconds","1.0000000")+ans(92,"20 seconds","0.0000000")+"</answers><multichoice><single>1</single></multichoice></plugin_qtype_multichoice_question>")
v2 = q(10,"Handwashing time","multichoice","How long should you scrub hands when handwashing? (food code, HACCP, foodborne)",
  "<plugin_qtype_multichoice_question><answers>"+ans(101,"10 seconds","0.0000000")+ans(102,"20 seconds","1.0000000")+"</answers><multichoice><single>1</single></multichoice></plugin_qtype_multichoice_question>")
m4 = f"<question_categories><question_category id='5'><name>Hygiene</name><question_bank_entries><question_bank_entry id='1'><question_version><question_versions id='1'><version>1</version><questions>{v1}</questions></question_versions><question_versions id='2'><version>2</version><questions>{v2}</questions></question_versions></question_version></question_bank_entry></question_bank_entries></question_category></question_categories>"
def mb(short):
    return f"<moodle_backup><information><backup_date>{int(time.time())}</backup_date><original_course_fullname>{short} full</original_course_fullname><original_course_shortname>{short}</original_course_shortname><contents/></information></moodle_backup>".encode()
fx = f"<files><file id='1'><contenthash>{ph}</contenthash><contextid>9</contextid><component>question</component><filearea>questiontext</filearea><itemid>1</itemid><filepath>/</filepath><filename>thermo.png</filename><filesize>{len(png)}</filesize></file></files>".encode()
with tarfile.open(OUT+"/m3.mbz","w:gz") as t:
    for n,d in {"moodle_backup.xml":mb("CA101_M3"),"files.xml":fx,"questions.xml":m3.encode(),f"files/{ph[:2]}/{ph}":png}.items():
        ti=tarfile.TarInfo(n); ti.size=len(d); t.addfile(ti, io.BytesIO(d))
with zipfile.ZipFile(OUT+"/m4.mbz","w") as z:
    z.writestr("moodle_backup.xml", mb("CA101_M4")); z.writestr("files.xml", b"<files/>"); z.writestr("questions.xml", m4)
