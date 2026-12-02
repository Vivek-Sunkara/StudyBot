"use client";

import { useEffect, useRef, useState } from "react";

type Source = {document:string;page:number;score:number;chunk_id:number};
type Message = {role:"user"|"assistant";content:string;sources?:Source[];time:string};
type KnowledgeDocument = {id:number;filename:string;file_type:string;chunks:number};
type Theme = "light"|"dark";

const LIMIT = 4;

export default function Home() {
  const [messages,setMessages] = useState<Message[]>([]);
  const [input,setInput] = useState("");
  const [busy,setBusy] = useState(false);
  const [status,setStatus] = useState("Ready to explore");
  const [documents,setDocuments] = useState<KnowledgeDocument[]>([]);
  const [theme,setTheme] = useState<Theme>("dark");
  const conversationId = useRef<string>(crypto.randomUUID());
  const docs = useRef<HTMLInputElement>(null);
  const image = useRef<HTMLInputElement>(null);
  const video = useRef<HTMLInputElement>(null);

  function toggleTheme() {
    setTheme(current=>{
      const next=current==="dark"?"light":"dark";
      document.documentElement.dataset.theme=next;
      localStorage.setItem("studyrag-theme",next);
      return next;
    });
  }

  function focusChat() {
    document.querySelector(".chat")?.scrollIntoView({behavior:"smooth",block:"center"});
  }

  function newChat() {
    setMessages([]);setInput("");setStatus("New study session");focusChat();
  }

  async function refreshKnowledge() {
    const r=await fetch("/api/documents");
    if(r.ok)setDocuments(await r.json());
  }

  async function chat(e:React.FormEvent) {
    e.preventDefault();
    const text=input.trim();
    if(!text||busy)return;
    setMessages(m=>[...m,{role:"user",content:text,time:new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})}]);
    setInput(""); setBusy(true); setStatus("Retrieving...");
    try {
      const r=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({message:text,conversation_id:conversationId.current})});
      const d=await r.json(); if(!r.ok)throw new Error(d.detail||"Request failed");
      setMessages(m=>[...m,{role:"assistant",content:d.answer,sources:d.sources,time:new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})}]);
      setStatus(d.mode);
    } catch(err) { setMessages(m=>[...m,{role:"assistant",content:String(err),time:new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})}]); setStatus("Error"); }
    finally {setBusy(false);}
  }

  async function upload(file:File, endpoint:string) {
    if(file.size>LIMIT*1024*1024){setStatus(`Maximum file size is ${LIMIT} MB`);return;}
    setBusy(true);setStatus(`Processing ${file.name}...`);
    try {
      const form=new FormData();form.append("file",file);
      const r=await fetch(endpoint,{method:"POST",body:form});
      const d=await r.json();if(!r.ok)throw new Error(d.detail||"Processing failed");
      if(endpoint.endsWith("documents")) setStatus(`Indexed ${d.chunks} chunks`);
      else {
        const text=endpoint.endsWith("image")
          ? d.description
            ? `Image description\n\n${d.description}\n\nImage indexed in your study knowledge base.\nDimensions: ${d.width} × ${d.height}`
            : `Image analysis\nDimensions: ${d.width} × ${d.height}\nBrightness: ${d.brightness}\nContrast: ${d.contrast_std}\nSharpness: ${d.sharpness_score}\nEdge density: ${d.edge_density}\nContours: ${d.significant_contours}\n\n${d.note}`
          : `Video analysis\nDuration: ${d.duration_seconds}s\nFPS: ${d.fps}\nFrames: ${d.frame_count}\nSampled: ${d.sampled_frames.length}\n\n${d.note}`;
        setMessages(m=>[...m,{role:"assistant",content:text,time:new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})}]);setStatus("Analysis complete");
      }
      await refreshKnowledge();
    } catch(err){setStatus(String(err));}
    finally{setBusy(false);}
  }

  useEffect(()=>{const saved=localStorage.getItem("studyrag-theme") as Theme|null;const initial=saved==="light"?"light":"dark";setTheme(initial);document.documentElement.dataset.theme=initial;Promise.all([fetch("/api/health"),fetch("/api/documents")]).then(async ([health,docsResponse])=>{const d=await health.json();if(docsResponse.ok)setDocuments(await docsResponse.json());setStatus(`Ready · ${d.documents} documents · ${d.chunks} chunks`);}).catch(()=>setStatus("Backend unavailable"));},[]);

  return <main className="shell">
    <header className="workspace-header"><div><span className="live-dot"></span><span className="header-status">AI study space <b>·</b> {documents.length} sources indexed</span></div><button className="theme-toggle" onClick={toggleTheme} aria-label={`Switch to ${theme==="dark"?"light":"dark"} mode`} title="Toggle light and dark mode"><span className="eclipse"><i></i></span><span>{theme==="dark"?"Dark":"Light"}</span></button></header>
    <div className="layout">
      <aside className="knowledge-panel">
        <div className="eyebrow">YOUR STUDY SPACE</div><h2>Knowledge base</h2><p>Upload notes, images, or videos from the composer. Described images become searchable study material.</p>
        <button className="panel-action" onClick={()=>docs.current?.click()} disabled={busy}>Add study notes</button>
        <input ref={docs} hidden type="file" accept=".pdf,.docx,.txt,.md" onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)upload(f,"/api/documents")}}/>
        <input ref={image} hidden type="file" accept="image/*" onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)upload(f,"/api/analyze-image")}}/>
        <input ref={video} hidden type="file" accept="video/*" onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)upload(f,"/api/analyze-video")}}/>
        <div className="note">{LIMIT} MB per file · PDF, DOCX, TXT, MD, images, and video</div>
        <div className="document-list"><div className="section-label">INDEXED MATERIAL <span>{documents.length}</span></div>{documents.length?documents.map(doc=><div className="document-item" key={doc.id}><div className="file-icon">{doc.file_type===".image"?"IMG":doc.file_type.replace(".","").toUpperCase()}</div><div><strong>{doc.filename}</strong><small>{doc.chunks} indexed chunk{doc.chunks===1?"":"s"}</small></div></div>):<div className="document-empty">Your uploaded material will appear here.</div>}</div>
      </aside>
      <section className="chat">
        <div className="messages">
          {!messages.length&&<div className="empty"><div className="empty-mark">S</div><h2>Start a study conversation</h2><p>Ask about your uploaded material, request an explanation, or add an image for a visual description.</p></div>}
          {messages.map((m,i)=><article className={`message ${m.role}`} key={i}><div className="message-head"><b>{m.role==="user"?"You":"StudyRAG"}</b><time>{m.time}</time></div><div>{m.content}</div>{m.sources?.length?<div className="sources"><b>Grounded in</b>{m.sources.map(s=><div className="source-item" key={s.chunk_id}><span>{s.document}</span><small>page {s.page} · relevance {s.score}</small></div>)}</div>:null}</article>)}
          {busy&&<div className="typing"><span></span><span></span><span></span><em>{status}</em></div>}
        </div>
        <form onSubmit={chat} className="composer"><div className="attach-group"><button className="attach" type="button" aria-label="Add study notes" title="Add study notes" onClick={()=>docs.current?.click()} disabled={busy}>＋</button><button className="attach" type="button" aria-label="Describe image" title="Describe image" onClick={()=>image.current?.click()} disabled={busy}>◌</button><button className="attach" type="button" aria-label="Analyze video" title="Analyze video" onClick={()=>video.current?.click()} disabled={busy}>▣</button></div><textarea value={input} onChange={e=>setInput(e.target.value)} rows={1} placeholder="Ask anything about your material" disabled={busy}/><button className="send" disabled={busy||!input.trim()} aria-label="Send message">{busy?"...":"➤"}</button></form>
      </section>
    </div>
  </main>
}
