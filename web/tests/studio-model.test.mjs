import test from "node:test";
import assert from "node:assert/strict";
import { serverBusy, normalizeChoices, friendlyFailure, buildTimeline, isProcessing, renderView, stepDetails, thinkingLabel } from "../src/studio/model.ts";

const T0 = Date.parse("2026-10-20T10:00:00Z");
const at = s => new Date(T0 + s * 1000).toISOString();
const msg = (id, role, s, content = "x") => ({ id, role, content, attachments: [], created_at: at(s) });
const ev = (seq, type, s, data = {}) => ({ id: seq, seq, type, data, created_at: at(s) });
const near = s => Date.parse(at(s)) + 1000;
const project = (state = {}, status = "running") => ({ id: "p1", conversation_id: "c", engine: "motion", title: "T", status, current_version: 1, state, created_at: at(0), updated_at: at(0) });

test('reload keeps saved narration even when completion has no text', () => {
  const messages=[msg(1,'assistant',2,'گزارش ذخیره‌شدهٔ موتور')];
  const events=[ev(1,'assistant.response.delta',1,{response_id:'r',text:'گزارش'}),ev(2,'assistant.response.completed',2,{response_id:'r',message_id:1})];
  const items=buildTimeline({messages,events,projects:[],processing:false});
  assert.deepEqual(items.filter(i=>i.kind==='message').map(i=>i.content),['گزارش ذخیره‌شدهٔ موتور']);
});

test('legacy selection requests are neutral, not failures', () => {
  const items=buildTimeline({messages:[msg(1,'assistant',2,'عملیات متوقف شد: یکی از گزینه‌های همین مرحله را انتخاب کنید.')],events:[ev(1,'tool.failed',1,{message:'یکی از گزینه‌های همین مرحله را انتخاب کنید.'})],projects:[],processing:false});
  const activity=items.find(i=>i.kind==='activity');
  assert.equal(activity.steps[0].status,'done');
  assert.equal(activity.steps[0].label,'منتظر انتخاب شما');
  assert.match(items.find(i=>i.kind==='message').content,/منتظر انتخاب شما/);
});

test('real model deltas update one bubble and reconcile with the saved message', () => {
  const events=[ev(1,'assistant.response.started',1,{response_id:'r1'}),
    ev(2,'assistant.response.delta',2,{response_id:'r1',text:'سلام'}),
    ev(3,'assistant.response.delta',3,{response_id:'r1',text:'سلام، لینک دوره را بررسی می‌کنم.'})];
  let items=buildTimeline({messages:[msg(1,'user',0)],events,projects:[],processing:true});
  assert.equal(items.filter(i=>i.kind==='message' && i.role==='assistant').length,1);
  assert.equal(items.at(-1).content,'سلام، لینک دوره را بررسی می‌کنم.');
  items=buildTimeline({messages:[msg(1,'user',0),msg(2,'assistant',4,'سلام، لینک دوره را بررسی می‌کنم.')],
    events:[...events,ev(4,'assistant.response.completed',4,{response_id:'r1',message_id:2,text:'سلام، لینک دوره را بررسی می‌کنم.'})],projects:[],processing:false});
  assert.equal(items.filter(i=>i.kind==='message' && i.role==='assistant').length,1);
});

test('legacy canned receipts are hidden without deleting other narration', () => {
  const items=buildTimeline({messages:[],events:[ev(1,'agent.narration',1,{narration_id:'received:1',message:'canned'}),
    ev(2,'agent.narration',2,{narration_id:'real-step',message:'Actual engine update'})],projects:[],processing:false});
  assert.equal(items.length,1);
  assert.equal(items[0].content,'Actual engine update');
});

test('phase heartbeats do not flood chat messages', () => {
  const items = buildTimeline({messages:[],events:[ev(1,'agent.narration',1,{narration_id:'phase:planning:15',message:'waiting'})],projects:[],processing:false});
  assert.equal(items.filter(i=>i.kind==='message').length,0);
});

test('uploaded logo approval gate is actionable without waiting for a heartbeat', () => {
  const args = {sending:false, messages:[msg(1,'user',1,'attached')],
    events:[ev(1,'message.started',2)], now:T0+3000,
    project:project({manual_checkpoint:{id:'logo',logo_attachment_id:'image'}},'awaiting_confirmation')};
  assert.equal(isProcessing(args),false);
  assert.equal(isProcessing({...args,sending:true}),true);
});

test('a new render moves its single card after the revision message', () => {
  const items=buildTimeline({messages:[msg(1,'user',0),msg(2,'user',10,'replace logo')],
    events:[ev(1,'render.started',1,{project_id:'p1'}),ev(2,'tool.progress',1,{project_id:'p1',stage:'cloud rendering'}),ev(3,'render.started',11,{project_id:'p1'}),ev(4,'tool.progress',11,{project_id:'p1',stage:'cloud rendering'})],
    projects:[project({last_observed:{status:'running',stage:'cloud rendering',progress:97}})],processing:true});
  assert.equal(items.filter(i=>i.kind==='render').length,1);
  assert.equal(items.at(-1).kind,'render');
  assert.equal(items.at(-1).startedAt,T0+11000);
});

test('agent narration is persistent conversational text and waiting updates replace one message', () => {
  const events = [ev(1,'tool.started',1,{tool:'creative_motion'}),
    ev(2,'agent.narration',2,{narration_id:'stage',message:'Designing'}),
    ev(3,'agent.narration',30,{narration_id:'wait',message:'Waiting 30s'}),
    ev(4,'agent.narration',60,{narration_id:'wait',message:'Waiting 60s'})];
  const items=buildTimeline({messages:[msg(1,'user',0)],events,projects:[],processing:true});
  const notes=items.filter(i=>i.kind==='message' && i.narration);
  assert.equal(notes.length,2);
  assert.equal(notes[1].content,'Waiting 60s');
  assert.equal(items.find(i=>i.kind==='activity').steps[0].status,'active');
  assert.deepEqual(items,buildTimeline({messages:[msg(1,'user',0)],events,projects:[],processing:true}));
});

test("repeated progress events fold into one step but keep every event", () => {
  const events = [ev(1, "tool.progress", 2, { project_id: "p1", stage: "generating assets", progress: 10 }), ev(2, "tool.progress", 3, { project_id: "p1", stage: "generating assets", progress: 40 }), ev(3, "tool.progress", 4, { project_id: "p1", stage: "generating assets", progress: 70 })];
  const items = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [project()], processing: true });
  const activity = items.find(i => i.kind === "activity");
  assert.equal(activity.steps.length, 1);
  assert.equal(activity.steps[0].progress, 70);
  assert.equal(activity.steps[0].events.length, 3);
  assert.equal(activity.steps[0].status, "active");
});

test("render progress never creates activity rows: one render card per project", () => {
  const events = [1, 2, 3, 4].map(n => ev(n, "tool.progress", 5 + n, { project_id: "p1", stage: "cloud rendering", progress: 90 + n }));
  const items = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [project({ last_observed: { stage: "cloud rendering", progress: 94 } })], processing: true });
  assert.equal(items.filter(i => i.kind === "render").length, 1);
  assert.equal(items.filter(i => i.kind === "activity").length, 0);
});

test("earlier steps become done only because later work started; the last stays active only while processing", () => {
  const events = [ev(1, "tool.started", 1, { tool: "inspect_url", message: "a" }), ev(2, "tool.started", 2, { tool: "create_storyboard", message: "b" })];
  const live = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [], processing: true }).find(i => i.kind === "activity");
  assert.deepEqual(live.steps.map(s => s.status), ["done", "active"]);
  assert.equal(live.live, true);
  const idle = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [], processing: false }).find(i => i.kind === "activity");
  assert.deepEqual(idle.steps.map(s => s.status), ["done", "done"]);
});

test("a failed step stays failed", () => {
  const events = [ev(1, "tool.started", 1, { tool: "inspect_url" }), ev(2, "tool.failed", 2, { message: "boom" })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [], processing: false }).find(i => i.kind === "activity");
  assert.equal(a.steps.at(-1).status, "failed");
  assert.equal(stepDetails(a.steps.at(-1)).failed, true);
});

test("every step with a recorded event opens to its log; one with none has nothing to open", () => {
  const events = [ev(1, "tool.progress", 1, { project_id: "p1", stage: "planning", message: "Planning the edit" })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [project()], processing: false }).find(i => i.kind === "activity");
  assert.equal(stepDetails(a.steps[0]).updates, 1);                                   // its log has the event
  assert.equal(stepDetails({ ...a.steps[0], events: [], notes: [], request: undefined }), null);
});

test("English stage names never reach a Persian chat; the raw text stays in the log", () => {
  const raw = [ev(1, "tool.progress", 1, { project_id: "p1", stage: "designing motion scenes", message: "designing motion scenes" }),
               ev(2, "tool.progress", 2, { project_id: "p1", stage: "queued", message: "queued" }),
               ev(3, "tool.progress", 3, { project_id: "p1", stage: "something new", message: "something new happened here" })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events: raw, projects: [project()], processing: false }).find(i => i.kind === "activity");
  const shown = a.steps.flatMap(step => [step.label, ...step.notes]).join(" | ");
  assert.doesNotMatch(shown, /[a-zA-Z]{4}/);                                          // nothing in plain English is shown
  assert.match(a.steps.map(step => step.label).join(" "), /طراحی صحنه‌های موشن/);
  assert.equal(a.steps.flatMap(step => step.events).length, 3);                       // ...and every raw event is still in the logs
});

test("only the latest unanswered question is actionable", () => {
  const q = ev(1, "question.required", 1, { question: "?", choices: ["a", "b"] });
  const items = buildTimeline({ messages: [msg(1, "user", 0), msg(2, "assistant", 1)], events: [q], projects: [], processing: false });
  assert.equal(items.filter(i => i.kind === "question").length, 1);
  const answered = buildTimeline({ messages: [msg(1, "user", 0), msg(2, "assistant", 1), msg(3, "user", 5)], events: [q], projects: [], processing: false });
  assert.equal(answered.filter(i => i.kind === "question").length, 0);
});

test("pending user message is appended immediately", () => {
  const items = buildTimeline({ messages: [], events: [], projects: [], pending: { id: "p", content: "hello", attachments: [], createdAt: T0 }, processing: true });
  assert.equal(items.at(-1).kind, "message");
  assert.equal(items.at(-1).pending, true);
});

test("renderView is truthful about each phase", () => {
  assert.equal(renderView(undefined).phase, "idle");
  assert.equal(renderView(project({ last_observed: { stage: "rendering", progress: 40 } })).phase, "rendering");
  assert.equal(renderView(project({ last_observed: { stage: "rendering", progress: 100 } })).phase, "finalizing");
  assert.equal(renderView(project({ last_observed: { output: "/api/x" } }, "done")).phase, "done");
  assert.equal(renderView(project({}, "done")).phase, "finalizing");
  assert.equal(renderView(project({ last_observed: { message: "bad" } }, "error")).phase, "failed");
  assert.equal(renderView({ ...project({ last_observed: { stage: "transcribing" } }), engine: "talking" }).phase, "queued");
  // a storyboard video shows the render card only while frames are really rendered: designing the scenes is a step of the chat
  assert.equal(renderView(project({ last_observed: { stage: "designing motion scenes" } })).phase, "idle");
  assert.equal(renderView(project({ last_observed: { stage: "adding subtitles" } })).phase, "idle");
});

test("each designed scene is its own step with its request and response", () => {
  const at = n => ({ created_at: new Date(1e12 + n * 1000).toISOString() });
  const events = [
    { seq: 1, type: "tool.progress", data: { project_id: "p1", stage: "designing scene 2", message: "صحنهٔ ۲: طراحی شروع شد", request: "عنوان: ا" }, ...at(1) },
    { seq: 2, type: "tool.completed", data: { project_id: "p1", stage: "designing scene 2", message: "صحنهٔ ۲: طراحی تأیید شد", request: "عنوان: ا", response: "وضعیت: تأییدشده" }, ...at(2) },
    { seq: 3, type: "tool.progress", data: { project_id: "p1", stage: "designing scene 3", message: "صحنهٔ ۳: طراحی شروع شد", request: "عنوان: ب" }, ...at(3) },
  ];
  const items = buildTimeline({ messages: [], events, projects: [project({}, "running")], processing: true });
  const steps = items.filter(item => item.kind === "activity").flatMap(item => item.steps);
  assert.equal(steps.length, 2);
  assert.match(steps[0].label, /صحنهٔ 2/);
  assert.equal(steps[0].response, "وضعیت: تأییدشده");
  assert.equal(steps[0].request, "عنوان: ا");
});

test('a rendered candidate needing QC review is not a render failure', () => {
  const view=renderView(project({candidate_output:'exports/v1.mp4',creative_review:{status:'needs_attention',summary:'review'},last_observed:{status:'error'}},'error'));
  assert.equal(view.phase,'done');assert.equal(view.review,true);
  assert.equal(view.output,'exports/v1.mp4');
});

test("a finished project opened from history gets an inline render card", () => {
  const items = buildTimeline({ messages: [msg(1, "assistant", 1)], events: [], projects: [project({ last_observed: { output: "/api/x" } }, "done")], processing: false });
  assert.equal(items.at(-1).kind, "render");
});

test("processing flags", () => {
  assert.equal(isProcessing({ sending: true, messages: [], events: [] }), true);
  const m = [msg(1, "user", 0)];
  assert.equal(isProcessing({ sending: false, messages: m, events: [], now: T0 + 5000 }), true);
  assert.equal(isProcessing({ sending: false, messages: m, events: [], now: T0 + 10 * 60000 }), false);
  assert.equal(isProcessing({ sending: false, messages: m, events: [ev(1, "tool.failed", 2)], now: T0 + 5000 }), false);
  assert.equal(isProcessing({ sending: false, messages: [msg(1, "user", 0), msg(2, "assistant", 1)], events: [], now: T0 + 2000 }), false);
  assert.equal(thinkingLabel([ev(1, "message.started", 1)], m), "دارم درخواست شما را می‌خوانم…");
  assert.equal(thinkingLabel([], m), "دارم درخواست شما را می‌خوانم…");
});

test("the waiting line and the step names say what is actually happening", () => {
  const m = [msg(1, "user", 0)];
  const tool = (type, data, seq) => ({ ...ev(seq, type, seq), type, data });
  assert.equal(thinkingLabel([tool("tool.started", { tool: "create_motion_graphic" }, 1)], m), "ساخت موشن‌گرافیک…");
  assert.equal(thinkingLabel([tool("tool.started", { tool: "medium_plan" }, 1)], m), "برنامه‌ریزی مراحل کار…");
  assert.equal(thinkingLabel([tool("assistant.response.delta", { response_id: "a", text: "x" }, 1)], m), "دارم پاسخ را می‌نویسم…");
  assert.equal(thinkingLabel([tool("motion.progress", { status: "writing" }, 1)], m), "ساخت موشن‌گرافیک در جریان است…");
  const items = buildTimeline({ messages: [], events: [{ ...tool("tool.started", { tool: "future_tool", message: "بررسی نام‌ها در فایل" }, 1), created_at: "2026-10-24T10:00:00Z" }], projects: [], pending: null, processing: true });
  assert.equal(items[0].steps[0].label, "بررسی نام‌ها در فایل");                  // an unknown tool shows its own description, not "در حال تدوین"
  const requested = buildTimeline({ messages: [], events: [{ ...tool("tool.started", { tool: "inspect_media", request: "{\n \"attachment_id\": \"a1\"\n}" }, 1), created_at: "2026-10-24T10:00:00Z" }], projects: [], pending: null, processing: true });
  assert.match(requested.find(i => i.kind === "activity").steps[0].request, /attachment_id/);
});

test("AI waiting updates share one operation and preserve a later attempt", () => {
  const events = [
    ev(1, "tool.started", 1, {tool:"creative_concepts", activity_id:"one", thinking:true}),
    ev(2, "tool.progress", 16, {tool:"creative_concepts", activity_id:"one", thinking:true, message:"Waiting 15 seconds"}),
    ev(3, "tool.completed", 20, {tool:"creative_concepts", activity_id:"one", thinking:false}),
    ev(4, "tool.started", 21, {tool:"creative_concepts", activity_id:"two", thinking:true}),
  ];
  const block = buildTimeline({messages:[msg(1,"user",0)],events,projects:[],processing:true}).find(i=>i.kind==="activity");
  assert.equal(block.steps.length,2);
  assert.equal(block.steps[0].events.length,3);
  assert.equal(block.steps[0].status,"done");
  assert.equal(block.steps[1].status,"active");
  assert.equal(block.steps[1].label,"بررسی ایده‌های تدوین");
});

test("object choices from the backend become labelled answers, never [object Object]", () => {
  const styles = [{ id: "talking_1", label: "صحبتی ۱" }, { id: "talking_2", label: "صحبتی ۲" }];
  assert.deepEqual(normalizeChoices(styles, "talking_style"), [{ label: "صحبتی ۱", value: "سبک talking_1" }, { label: "صحبتی ۲", value: "سبک talking_2" }]);
  assert.deepEqual(normalizeChoices(["a", "b"]), [{ label: "a", value: "a" }, { label: "b", value: "b" }]);
  assert.deepEqual(normalizeChoices(undefined), []);
});

test("timeouts get a plain-language summary", () => {
  assert.match(friendlyFailure("LM API ReadTimeout"), /مهلت/);
  assert.equal(friendlyFailure("some other failure"), "some other failure");
});

test("a non-render failure is shown once, as a failed step, not as a render card", () => {
  const events = [ev(1, "tool.progress", 1, { project_id: "p1", stage: "editing text", progress: 30 }), ev(2, "tool.failed", 2, { project_id: "p1", stage: "", message: "LM API ReadTimeout" })];
  const items = buildTimeline({ messages: [msg(1, "user", 0)], events, projects: [project({ last_observed: { status: "error", message: "LM API ReadTimeout" } }, "error")], processing: false });
  assert.equal(items.filter(i => i.kind === "render").length, 0);
  assert.equal(items.find(i => i.kind === "activity").steps.at(-1).status, "failed");
});

test('every engine opens the render card only when its cloud render starts, never while it prepares', () => {
  for (const engine of ['talking', 'motion', 'localize']) {
    const preparing = { id: 'p1', engine, status: 'running', title: 't', updated_at: '2026-01-01T00:00:10Z', state: { render_started: true, last_observed: { stage: 'planning render', progress: 35 } } };
    assert.ok(!buildTimeline({ messages: [], events: [], projects: [preparing], processing: true }).some(item => item.kind === 'render'));
    assert.ok(!buildTimeline({ messages: [], events: [ev(1, 'render.started', 1, { project_id: 'p1' }), ev(2, 'tool.progress', 2, { project_id: 'p1', stage: 'rendering' })], projects: [preparing], processing: true }).some(item => item.kind === 'render'));
    const cloud = { ...preparing, state: { render_started: true, last_observed: { stage: 'cloud provisioning', progress: 40 } } };
    assert.ok(buildTimeline({ messages: [], events: [ev(1, 'tool.started', 2, { project_id: 'p1', stage: 'cloud render' })], projects: [cloud], processing: true }).some(item => item.kind === 'render' && item.projectId === 'p1'));
    assert.ok(buildTimeline({ messages: [], events: [], projects: [cloud], processing: true }).some(item => item.kind === 'render' && item.projectId === 'p1'));
  }
});

test('a finished version stays as its own message; the next run gets a new card only when its cloud render starts', () => {
  const base = { id: 'p1', engine: 'talking', title: 't', updated_at: at(200) };
  const events = [ev(1, 'tool.progress', 10, { project_id: 'p1', stage: 'cloud rendering' }), ev(2, 'render.completed', 20, { project_id: 'p1', status: 'done' })];
  const messages = [msg(1, 'user', 0), msg(2, 'user', 100, 'again')];
  const editing = { ...base, status: 'running', state: { output_files: ['talking_reel_v1.mp4'], last_observed: { stage: 'claude talking', progress: 20 } } };
  let cards = buildTimeline({ messages, events: [...events, ev(3, 'tool.progress', 110, { project_id: 'p1', stage: 'claude talking' })], projects: [editing], processing: true }).filter(i => i.kind === 'render');
  assert.deepEqual(cards.map(c => c.version), [1]);
  const cloud = { ...editing, state: { ...editing.state, last_observed: { stage: 'cloud rendering', progress: 60 } } };
  const items = buildTimeline({ messages, events: [...events, ev(3, 'tool.progress', 150, { project_id: 'p1', stage: 'cloud rendering' })], projects: [cloud], processing: true });
  cards = items.filter(i => i.kind === 'render');
  assert.deepEqual(cards.map(c => c.version), [1, undefined]);
  assert.ok(items.indexOf(cards[0]) < items.findIndex(i => i.kind === 'message' && i.content === 'again'));
  assert.equal(items.at(-1), cards[1]);
});

test('the Claude talking engine shows no render card while it plans, cuts and draws; only when it renders', () => {
  const editing = { id: 'p1', engine: 'talking', status: 'running', title: 't', updated_at: '2026-01-01T00:00:10Z', state: { render_started: true, last_observed: { stage: 'claude talking', progress: 18 } } };
  assert.ok(!buildTimeline({ messages: [], events: [], projects: [editing], processing: true }).some(item => item.kind === 'render'));
  const rendering = { ...editing, state: { render_started: true, last_observed: { stage: 'cloud rendering', progress: 70 } } };
  assert.ok(buildTimeline({ messages: [], events: [], projects: [rendering], processing: true }).some(item => item.kind === 'render' && item.projectId === 'p1'));
});

test('a running render card is the last item and its clock starts at the latest request', () => {
  const running = { id: 'p1', engine: 'talking', status: 'running', title: 't', updated_at: at(1), state: { render_started: true, last_observed: { stage: 'cloud rendering', progress: 74 } } };
  const messages = [msg(1, 'user', 0), msg(2, 'assistant', 2), msg(3, 'user', 100), msg(4, 'assistant', 101, 'پذیرفته شد')];
  const events = [ev(1, 'render.started', 1, { project_id: 'p1' }), ev(2, 'tool.progress', 2, { project_id: 'p1', stage: 'cloud rendering', progress: 10 })];
  const items = buildTimeline({ messages, events, projects: [running], processing: true });
  assert.equal(items[items.length - 1].kind, 'render');
  assert.equal(items[items.length - 1].startedAt, T0 + 100 * 1000);
});

test('the card of a finished render waiting for review is also the last item, after later messages', () => {
  const finished = { id: 'p1', engine: 'talking', status: 'running', title: 't', updated_at: at(50), state: { candidate_output: '/x/v2.mp4', creative_review: { status: 'pending' }, last_observed: { stage: 'done' } } };
  const messages = [msg(1, 'user', 0), msg(2, 'assistant', 60, 'پیام بعدی')];
  const events = [ev(1, 'tool.progress', 1, { project_id: 'p1', stage: 'cloud rendering' })];
  const items = buildTimeline({ messages, events, projects: [finished], processing: false });
  assert.equal(items[items.length - 1].kind, 'render');
});

test('a ready plan releases stale analysis busy state without unlocking subsequent work', () => {
  const busy = ev(1, 'work.state', 0, { busy: true });
  const ready = ev(2, 'plan.ready', 5, { project_id: 'p1', version: 1 });
  assert.equal(serverBusy([busy, ready], true), false);
  assert.equal(serverBusy([busy, ready, ev(3, 'work.state', 6, { busy: true })], false, near(6)), true);
});

test('a motion job that failed after the last busy signal is not busy any more', () => {
  const busy = ev(1, 'work.state', 0, { busy: true });
  assert.equal(serverBusy([busy], false, near(0)), true);
  assert.equal(serverBusy([busy, ev(2, 'job.failed', 5)], false), false);
  assert.equal(serverBusy([busy, ev(2, 'motion.progress', 5, { status: 'failed' })], true), false);
  assert.equal(serverBusy([busy, ev(2, 'motion.completed', 5)], true), false);
  assert.equal(serverBusy([ev(1, 'job.failed', 1), ev(2, 'work.state', 2, { busy: true })], false, near(2)), true);
});

test('a "busy" left by a worker that died is dropped once the server says nothing runs and no event came for two minutes', () => {
  const busy = ev(1, 'work.state', 0, { busy: true });
  const later = Date.parse(at(0)) + 3 * 60 * 1000;
  assert.equal(serverBusy([busy], false, later), false);
  assert.equal(serverBusy([busy], true, later), true);          // the server still says it is working
  assert.equal(serverBusy([busy], undefined, later), true);     // unknown: keep the event's word
  assert.equal(serverBusy([busy], false, Date.parse(at(0)) + 30 * 1000), true);   // recent: still busy
});

test("the creative stages have their own Persian names", () => {
  const raw = [ev(1, "tool.started", 1, { tool: "creative_script", message: "دارم متن گفتاری فارسی را می‌نویسم." }),
               ev(2, "tool.started", 2, { tool: "creative_script_review", message: "منتقد مستقل سناریو را می‌خواند." })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events: raw, projects: [], processing: false }).find(i => i.kind === "activity");
  assert.deepEqual(a.steps.map(step => step.label), ["نوشتن سناریو", "نقد مستقل سناریو"]);
});

test("a step shows its request, its answer and the call numbers; the waiting wording is just «working»", () => {
  const raw = [ev(1, "tool.started", 1, { tool: "creative_script", activity_id: "a", request: "[user]\nبنویس", message: "دارم متن را می‌نویسم." }),
               ev(2, "tool.progress", 2, { tool: "creative_script", activity_id: "a", elapsed_seconds: 15, message: "در انتظار پاسخ سرویس هوش مصنوعی · 15 ثانیه" }),
               ev(3, "tool.completed", 3, { tool: "creative_script", activity_id: "a", response: "متن سناریو", actual_model: "m-1", input_tokens: 90, output_tokens: 40, latency_ms: 4200, message: "پاسخ دریافت شد" })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events: raw, projects: [], processing: false }).find(i => i.kind === "activity");
  const step = a.steps[0], details = stepDetails(step);
  assert.equal(details.request, "[user]\nبنویس");
  assert.equal(details.response, "متن سناریو");
  assert.deepEqual([details.run.model, details.run.inputTokens, details.run.outputTokens, details.run.latencyMs], ["m-1", 90, 40, 4200]);
  assert.ok(!step.notes.some(note => /سرویس هوش مصنوعی/.test(note)));
});

test("a step still waiting has a request and no answer yet", () => {
  const raw = [ev(1, "tool.started", 1, { tool: "creative_script", activity_id: "b", request: "درخواست", message: "دارم می‌نویسم." }),
               ev(2, "tool.progress", 2, { tool: "creative_script", activity_id: "b", elapsed_seconds: 15, message: "در حال کار" })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events: raw, projects: [], processing: true }).find(i => i.kind === "activity");
  const details = stepDetails(a.steps[0]);
  assert.equal(a.steps[0].status, "active");
  assert.equal(details.response, undefined);
  assert.equal(details.request, "درخواست");
});

test("the same stage reported twice is one row; two attempts of one tool stay two rows", () => {
  const stage = [ev(1, "tool.progress", 1, { project_id: "p1", stage: "storyboard ready" }), ev(2, "storyboard.ready", 2, { project_id: "p1" })];
  const a = buildTimeline({ messages: [msg(1, "user", 0)], events: stage, projects: [project()], processing: false }).find(i => i.kind === "activity");
  assert.equal(a.steps.filter(step => step.label === "استوری‌بورد آماده است").length, 1);
});

test("an approval card is not repeated as raw confirm / edit buttons", () => {
  const q = ev(1, "question.required", 1, { question: "تأیید می‌کنید؟", choices: ["confirm", "edit"], action_id: "act-1" });
  const items = buildTimeline({ messages: [msg(1, "user", 0), msg(2, "assistant", 1)], events: [q], projects: [], processing: false });
  assert.equal(items.filter(i => i.kind === "question").length, 0);
});

test("a finished render ends the busy state that the last work.state left on", async () => {
  const { serverBusy } = await import("../src/studio/model.ts");
  const at = (seq, type, data = {}) => ({ seq, type, data, created_at: new Date(1e12 + seq * 1000).toISOString() });
  assert.equal(serverBusy([at(1, "work.state", { busy: true }), at(2, "tool.progress")], undefined, 1e12 + 3000), true);
  assert.equal(serverBusy([at(1, "work.state", { busy: true }), at(2, "render.completed")], undefined, 1e12 + 3000), false);
  assert.equal(serverBusy([at(1, "render.completed"), at(2, "work.state", { busy: true })], undefined, 1e12 + 3000), true);
});
