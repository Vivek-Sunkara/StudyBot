"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Sidebar, type WorkspaceView } from "./components/Sidebar";
import { ChatView } from "./components/ChatView";
import type {
  Conversation,
  KnowledgeGap,
  IconName,
  KnowledgeDocument,
  Source,
  StudyMessage,
  TopicMastery,
  UploadResult,
} from "./components/types";
import { ExamView } from "./components/ExamView";
import { GapReport } from "./components/GapReport";
import { LibraryView } from "./components/LibraryView";

type ResponseLanguage="auto"|"English"|"Telugu"|"Hindi"|"Tamil";
type AuthUser={id:string;name:string;email:string};
type AuthMode="login"|"register"|"forgot"|"verify";
type AuthFields={name:string;email:string;password:string;otp:string;newPassword:string};

function Icon({name,style}:{name:IconName;style?:React.CSSProperties}) {
  const p={width:"1em",height:"1em",viewBox:"0 0 24 24",fill:"none" as const,stroke:"currentColor",strokeWidth:1.8,strokeLinecap:"round" as const,strokeLinejoin:"round" as const,style,"aria-hidden":true as const,focusable:"false" as const};
  switch(name){
    case "chat":return <svg {...p}><path d="M4 5h16v11H8l-4 4V5Z"/><path d="M8 9h8M8 12.5h5"/></svg>;
    case "document":return <svg {...p}><path d="M7 3h7l5 5v13H7V3Z"/><path d="M14 3v5h5"/><path d="M9.3 12h5.4M9.3 15.5h5.4"/></svg>;
    case "image":return <svg {...p}><rect x="3" y="4" width="18" height="16" rx="2.2"/><circle cx="8.6" cy="9.6" r="1.5" fill="currentColor" stroke="none"/><path d="M21 16.2l-5.3-5.3a1.5 1.5 0 0 0-2.12 0L4 19.5"/></svg>;
    case "video":return <svg {...p}><rect x="2.5" y="6" width="13" height="12" rx="2.2"/><path d="M15.5 10.2 21 7v10l-5.5-3.2Z"/></svg>;
    case "calculator":return <svg {...p}><rect x="5" y="3" width="14" height="18" rx="2.2"/><path d="M8 7.2h8"/><path d="M8 11.2h.01M12 11.2h.01M16 11.2h.01M8 14.8h.01M12 14.8h.01M16 14.8h.01M8 18.4h.01M12 18.4h.01" strokeWidth={2.6}/></svg>;
    case "settings":return <svg {...p}><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.1a1.65 1.65 0 0 0-1-1.5 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.1a1.65 1.65 0 0 0 1.5-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>;
    case "attach":return <svg {...p}><path d="M17 7.2 9.4 14.8a2.6 2.6 0 0 1-3.68-3.68l7.6-7.6a4 4 0 1 1 5.66 5.66L11 17.14a1.4 1.4 0 0 1-1.98-1.98L15.5 8.7"/></svg>;
    case "send":return <svg {...p} strokeWidth={2}><path d="M4 12 20 4l-5.3 16-3.3-6.8L4 12Z"/></svg>;
    case "play":return <svg {...p} fill="currentColor" stroke="none"><path d="M8 5v14l11-7L8 5Z"/></svg>;
    case "list":return <svg {...p}><path d="M9 6h12M9 12h12M9 18h12"/><path d="M4 6h.01M4 12h.01M4 18h.01" strokeWidth={3}/></svg>;
    case "sparkle":return <svg {...p}><path d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.4l-1.9-5.6L4.5 10.9 10.1 9 12 3.5Z"/></svg>;
    case "exam":return <svg {...p}><path d="M8 4h8M9 3h6v3H9z"/><rect x="5" y="4.5" width="14" height="17" rx="2"/><path d="m8 12 1.5 1.5L12 11M13.5 12H16M8 17l1.5 1.5L12 16M13.5 17H16"/></svg>;
    case "gaps":return <svg {...p}><path d="M4 19V5M4 19h17"/><path d="m7 15 3-4 3 2 5-7"/></svg>;
    case "library":return <svg {...p}><path d="M5 4v16M10 4v16M15 5l4 14M3 20h18"/></svg>;
    case "chevron":return <svg {...p}><path d="m7 10 5 5 5-5"/></svg>;
    default:return null;
  }
}

const LIMIT_MB=4;

function ThemeToggle({theme,onToggle}:{theme:"light"|"dark";onToggle:()=>void}) {
  return <button
    type="button"
    className="theme-toggle"
    onClick={onToggle}
    aria-label={`Switch to ${theme==="dark"?"light":"dark"} mode`}
    title={`Switch to ${theme==="dark"?"light":"dark"} mode`}
  ><span className="sun-icon">☀️</span><span className="moon-icon">🌙</span><span className="eclipse"><i></i></span></button>;
}

export default function Home() {
  const pathname=usePathname();
  const router=useRouter();
  const [documents,setDocuments]=useState<KnowledgeDocument[]>([]);
  const [chatDocuments,setChatDocuments]=useState<KnowledgeDocument[]>([]);
  const [chats,setChats]=useState<Conversation[]>([]);
  const [topicMastery,setTopicMastery]=useState<TopicMastery[]>([]);
  const [knowledgeGaps,setKnowledgeGaps]=useState<KnowledgeGap[]>([]);
  const [examWeakTopics,setExamWeakTopics]=useState<string[]>([]);
  const [view,setView]=useState<WorkspaceView>("chat");
  const [theme,setTheme]=useState<"light"|"dark">("dark");
  const [responseLanguage,setResponseLanguage]=useState<ResponseLanguage>("auto");
  const [isMobile,setIsMobile]=useState(false);
  const [authUser,setAuthUser]=useState<AuthUser|null>(null);
  const [authReady,setAuthReady]=useState(false);
  const [authMode,setAuthMode]=useState<AuthMode>(pathname==="/signup"?"register":"login");
  const [authFields,setAuthFields]=useState<AuthFields>({name:"",email:"",password:"",otp:"",newPassword:""});
  const [authBusy,setAuthBusy]=useState(false);
  const [authMessage,setAuthMessage]=useState("");
  const [authError,setAuthError]=useState("");
  const [status,setStatus]=useState("Ready to explore");
  const [uploading,setUploading]=useState(false);
  const [initialMessages,setInitialMessages]=useState<StudyMessage[]>([]);
  const [prompt,setPrompt]=useState("");
  const [conversationId,setConversationId]=useState(()=>crypto.randomUUID());

  const refreshKnowledge=useCallback(async()=>{
    const response=await fetch("/api/documents");
    if(response.ok)setDocuments(await response.json());
  },[]);
  const refreshChats=useCallback(async()=>{
    const response=await fetch("/api/chats");
    if(response.ok)setChats(await response.json());
  },[]);
  const refreshChatDocuments=useCallback(async(id:string)=>{
    const response=await fetch(`/api/chats/${encodeURIComponent(id)}/documents`);
    if(response.ok)setChatDocuments(await response.json());
    else if(response.status===404)setChatDocuments([]);
  },[]);
  const refreshGaps=useCallback(async()=>{
    const response=await fetch("/api/gaps");
    if(!response.ok)throw new Error("Could not refresh topic mastery.");
    const data=await response.json();
    setTopicMastery(data.topics||[]);
    setKnowledgeGaps(data.gaps||[]);
  },[]);
  const focusChat=()=>document.querySelector<HTMLTextAreaElement>(".chat-composer textarea")?.focus();
  const newChat=()=>{
    setConversationId(crypto.randomUUID());
    setInitialMessages([]);
    setChatDocuments([]);
    setPrompt("");
    setView("chat");
    setStatus("New study session");
    focusChat();
  };

  function toggleTheme() {
    setTheme(current=>{
      const next=current==="dark"?"light":"dark";
      document.documentElement.dataset.theme=next;
      localStorage.setItem("studyrag-theme",next);
      return next;
    });
  }

  async function openChat(id:string):Promise<boolean> {
    const response=await fetch(`/api/chats/${encodeURIComponent(id)}`);
    if(!response.ok){setStatus("Could not open this conversation");return false;}
    const data=await response.json();
    const history:StudyMessage[]=(data.messages||[]).map((message:{role:"user"|"assistant";content:string;sources?:Source[]},index:number)=>({
      id:`${id}-${index}`,
      role:message.role,
      parts:[{type:"text",text:message.content}],
      metadata:{
        originalContent:message.content,
        ...(message.content.startsWith("Attached ")?{isAttachment:true}:{}),
        ...(message.sources?.length?{sources:message.sources}: {}),
      },
    }));
    setConversationId(id);
    setInitialMessages(history);
    setView("chat");
    await refreshChatDocuments(id);
    return true;
  }
  async function restoreMostRecentChat(availableChats:Conversation[]) {
    for(const chat of availableChats){
      if(await openChat(chat.id))return;
    }
    newChat();
  }

  async function renameItem(item:KnowledgeDocument|Conversation,type:"library"|"chat",requestedName:string) {
    const name=requestedName.trim();
    if(!name){setStatus("Name cannot be empty");return;}
    const response=await fetch(`/api/${type==="library"?"library":"chats"}/${item.id}`,{
      method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({name}),
    });
    const data=await response.json().catch(()=>({}));
    if(!response.ok){setStatus(data.detail||"Rename failed");return;}
    setStatus("Renamed successfully");
    await (type==="library"?refreshKnowledge():refreshChats());
  }
  async function deleteItem(item:KnowledgeDocument) {
    if(!window.confirm(`Delete ${item.filename}?`))return;
    const response=await fetch(`/api/library/${item.id}`,{method:"DELETE"});
    if(!response.ok){setStatus("Could not delete this item");return;}
    await refreshKnowledge();
    await refreshChatDocuments(conversationId);
  }
  async function deleteChat(item:Conversation) {
    if(!window.confirm(`Delete ${item.title}?`))return;
    const response=await fetch(`/api/chats/${item.id}`,{method:"DELETE"});
    if(!response.ok){setStatus("Could not delete chat");return;}
    if(conversationId===item.id)newChat();
    await refreshChats();
  }

  async function upload(file:File,attachToChat:boolean,selectedKind?:"document"|"image"|"video"):Promise<UploadResult|null> {
    if(file.size>LIMIT_MB*1024*1024){setStatus(`Maximum file size is ${LIMIT_MB} MB`);return null;}
    const kind=selectedKind||(file.type.startsWith("image/")?"image":file.type.startsWith("video/")?"video":"document");
    const endpoint=kind==="image"?"/api/analyze-image":kind==="video"?"/api/analyze-video":"/api/documents";
    setUploading(true);setStatus(`Reading ${file.name}...`);
    try {
      const form=new FormData();
      form.append("file",file);
      if(attachToChat)form.append("conversation_id",conversationId);
      const response=await fetch(endpoint,{method:"POST",body:form});
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(data.detail||"Processing failed");
      const content=kind==="document"
        ?`${file.name} is now searchable in this chat. ${data.chunks} knowledge chunks indexed.`
        :kind==="image"?(data.description||data.note||"Image attached.")
          :(data.note||"Video analysis complete.");
      const result:UploadResult={
        content,
        media:{type:kind,url:URL.createObjectURL(file),name:file.name},
        indexed:kind==="image"?Boolean(data.indexed):true,
      };
      setStatus(kind==="document"?"Document indexed":kind==="image"?(data.indexed?"Image understood and indexed":"Image diagnostics ready"):"Video analysis ready");
      await Promise.all([refreshKnowledge(),refreshChats()]);
      if(attachToChat)await refreshChatDocuments(conversationId);
      return attachToChat?result:null;
    } catch(error) {
      const message=error instanceof Error?error.message:"Could not process this file.";
      setStatus(message);
      if(attachToChat)throw error;
      return null;
    } finally {
      setUploading(false);
    }
  }

  async function loadWorkspace():Promise<Conversation[]> {
    const [health,docsResponse,chatsResponse,gapsResponse]=await Promise.all([
      fetch("/api/health"),fetch("/api/documents"),fetch("/api/chats"),fetch("/api/gaps"),
    ]);
    if(!health.ok)throw new Error("Study space is temporarily unavailable");
    if(!docsResponse.ok)throw new Error("Could not load your study documents.");
    if(!chatsResponse.ok)throw new Error("Could not load your saved conversations.");
    if(!gapsResponse.ok)throw new Error("Could not load topic mastery.");
    const data=await health.json();
    setDocuments(await docsResponse.json());
    const loadedChats:Conversation[]=await chatsResponse.json();
    setChats(loadedChats);
    const gapData=await gapsResponse.json();
    setTopicMastery(gapData.topics||[]);
    setKnowledgeGaps(gapData.gaps||[]);
    setStatus(`Ready · ${data.documents} documents · ${data.chunks} chunks`);
    return loadedChats;
  }

  async function submitAuth(event:React.FormEvent) {
    event.preventDefault();setAuthBusy(true);setAuthError("");setAuthMessage("");
    const endpoint=authMode==="register"?"/api/auth/register":authMode==="login"?"/api/auth/login":authMode==="forgot"?"/api/auth/forgot-password":"/api/auth/reset-password";
    const payload=authMode==="register"
      ?{name:authFields.name,email:authFields.email,password:authFields.password}
      :authMode==="login"
        ?{email:authFields.email,password:authFields.password}
        :authMode==="forgot"
          ?{name:authFields.name,email:authFields.email}
          :{name:authFields.name,email:authFields.email,otp:authFields.otp,new_password:authFields.newPassword};
    try {
      const response=await fetch(endpoint,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      const data=await response.json();
      if(!response.ok)throw new Error(data.detail||"Authentication failed");
      if(authMode==="forgot"){setAuthMode("verify");setAuthMessage(data.message);return;}
      if(authMode==="verify"){setAuthMode("login");setAuthFields(fields=>({...fields,password:"",otp:"",newPassword:""}));setAuthMessage(data.message);return;}
      setAuthUser(data);setAuthFields(fields=>({...fields,password:""}));
      try{const loadedChats=await loadWorkspace();await restoreMostRecentChat(loadedChats);}catch(error){setStatus(String(error));}
      router.replace("/");
    } catch(error) {
      setAuthError(error instanceof Error?error.message:"Authentication failed");
    } finally {
      setAuthBusy(false);setAuthReady(true);
    }
  }

  async function signOut() {
    let response:Response;
    try {
      response=await fetch("/api/auth/logout",{method:"POST"});
    } catch {
      setStatus("Could not securely sign out. Please try again.");
      return;
    }
    if(!response.ok){setStatus("Could not securely sign out. Please try again.");return;}
    setAuthUser(null);setAuthMode("login");
    setAuthFields(fields=>({...fields,password:"",otp:"",newPassword:""}));
    setAuthMessage("");setAuthError("");
    setDocuments([]);setChatDocuments([]);setChats([]);
    setTopicMastery([]);setKnowledgeGaps([]);
    setInitialMessages([]);setConversationId(crypto.randomUUID());setView("chat");
    router.replace("/");
  }

  async function addToGaps(question:string,answer:string,sources:Source[]) {
    const response=await fetch("/api/gaps",{
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({
        topic:question.slice(0,150),
        question,
        answer,
        sources:sources.map(({chunk_id,document_id,document,page,score})=>({chunk_id:String(chunk_id),document_id:String(document_id),document,page,score})),
      }),
    });
    const data=await response.json().catch(()=>({}));
    if(!response.ok){setStatus(data.detail||"Could not save this knowledge gap");return;}
    try {
      await refreshGaps();
      setStatus("Question added to your knowledge gaps");
    } catch(error) {
      setStatus(error instanceof Error?`Question saved; ${error.message}`:"Question saved, but topic mastery could not be refreshed.");
    }
  }
  function startFocusedExam(topics:string[]) {
    setExamWeakTopics(topics);
    setView("exam");
  }
  function openQuestionInChat(question:string) {
    setView("chat");
    setPrompt(question);
  }

  useEffect(()=>{
    const saved=localStorage.getItem("studyrag-theme") as "light"|"dark"|null;
    const initial=saved==="light"?"light":"dark";
    setTheme(initial);document.documentElement.dataset.theme=initial;
    const checkMobile=()=>setIsMobile(window.innerWidth<=700);
    checkMobile();window.addEventListener("resize",checkMobile);
    fetch("/api/auth/me").then(async response=>{
      if(!response.ok){setStatus("Sign in to access your study space");return;}
      setAuthUser(await response.json());
      const loadedChats=await loadWorkspace();
      await restoreMostRecentChat(loadedChats);
    }).catch(()=>setStatus("Backend unavailable")).finally(()=>setAuthReady(true));
    return ()=>window.removeEventListener("resize",checkMobile);
  },[]);

  useEffect(()=>{
    if(pathname==="/signup")setAuthMode("register");
    else if(pathname==="/login")setAuthMode("login");
  },[pathname]);

  useEffect(()=>{
    if(authReady&&authUser&&(pathname==="/login"||pathname==="/signup"))router.replace("/");
  },[authReady,authUser,pathname,router]);

  const currentChatTitle=chats.find(chat=>chat.id===conversationId)?.title||"New study session";
  if(!authReady&&pathname!=="/")return <main className="auth-shell"><div className="auth-loading">Opening your study space…</div></main>;
  if(!authUser&&pathname==="/")return <main className="landing-shell">
    <header className="landing-header">
      <ThemeToggle theme={theme} onToggle={toggleTheme}/>
      <Link className="landing-login" href="/login">Log in</Link>
      <Link className="landing-signup" href="/signup">Create account</Link>
    </header>
    <section className="landing-hero">
      <div className="logo-orbit landing-mark"><span>S</span></div>
      <span className="landing-eyebrow">YOUR PERSONAL STUDY SPACE</span>
      <h1>StudyRAG</h1>
      <blockquote>“Turn your notes into lasting understanding.”</blockquote>
      <p>Ask questions, explore your materials, and build confidence one idea at a time.</p>
      <div className="landing-actions">
        <Link className="landing-signup landing-primary-action" href="/signup">Create your account</Link>
        <Link className="landing-login landing-secondary-action" href="/login">Log in</Link>
      </div>
    </section>
    <div className="landing-footer">Your documents. Your learning. All in one place.</div>
  </main>;
  if(!authUser)return <main className="auth-shell">
    <div className="auth-public-header">
      <Link href="/" className="auth-home-link">← StudyRAG home</Link>
      <ThemeToggle theme={theme} onToggle={toggleTheme}/>
    </div>
    <section className="auth-card">
    <div className="auth-brand"><div className="logo-orbit"><span>S</span></div><div><strong>StudyRAG</strong><small>Your personal study space</small></div></div>
    <div className="auth-intro"><span className="nav-label">{authMode==="register"?"GET STARTED":authMode==="forgot"||authMode==="verify"?"ACCOUNT RECOVERY":"WELCOME BACK"}</span><h1>{authMode==="register"?"Create your account":authMode==="forgot"?"Reset your password":authMode==="verify"?"Check your email":"Sign in to StudyRAG"}</h1><p>{authMode==="verify"?"Enter the six-digit code and choose a new password.":authMode==="forgot"?"Enter the name and email address associated with your account.":authMode==="register"?"Save your study materials and conversations in one place.":"Continue learning with your study materials."}</p></div>
    <form className="auth-form" onSubmit={submitAuth}>
      {(authMode==="register"||authMode==="forgot"||authMode==="verify")&&<label>Full name<input autoComplete="name" required maxLength={120} value={authFields.name} onChange={event=>setAuthFields(fields=>({...fields,name:event.target.value}))} placeholder="Your name"/></label>}
      {authMode!=="verify"&&<label>Email address<input type="email" autoComplete="email" required maxLength={254} value={authFields.email} onChange={event=>setAuthFields(fields=>({...fields,email:event.target.value}))} placeholder="you@example.com"/></label>}
      {(authMode==="login"||authMode==="register")&&<label>Password<input type="password" autoComplete={authMode==="register"?"new-password":"current-password"} required minLength={authMode==="register"?10:1} maxLength={128} value={authFields.password} onChange={event=>setAuthFields(fields=>({...fields,password:event.target.value}))} placeholder={authMode==="register"?"At least 10 characters":"Your password"}/></label>}
      {authMode==="verify"&&<><label>Six-digit code<input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required value={authFields.otp} onChange={event=>setAuthFields(fields=>({...fields,otp:event.target.value.replace(/\D/g,"").slice(0,6)}))} placeholder="000000"/></label><label>New password<input type="password" autoComplete="new-password" required minLength={10} maxLength={128} value={authFields.newPassword} onChange={event=>setAuthFields(fields=>({...fields,newPassword:event.target.value}))} placeholder="At least 10 characters"/></label></>}
      {authError&&<p className="auth-feedback error" role="alert">{authError}</p>}
      {authMessage&&<p className="auth-feedback" role="status">{authMessage}</p>}
      <button className="auth-submit" type="submit" disabled={authBusy}>{authBusy?"Please wait…":authMode==="register"?"Create account":authMode==="forgot"?"Send verification code":authMode==="verify"?"Change password":"Sign in"}</button>
    </form>
    <div className="auth-links">{authMode==="login"?<><button type="button" onClick={()=>{setAuthMode("forgot");setAuthMessage("");setAuthError("");}}>Forgot password?</button><span>New here? <Link href="/signup">Create an account</Link></span></>:authMode==="register"?<span>Already have an account? <Link href="/login">Sign in</Link></span>:<button type="button" onClick={()=>{setAuthMode("login");setAuthMessage("");setAuthError("");router.replace("/login");}}>Back to sign in</button>}</div>
  </section></main>;

  return <main className="app-shell">
    <Sidebar
      view={view}
      documents={chatDocuments}
      currentChatTitle={currentChatTitle}
      userName={authUser.name}
      onNavigate={nextView=>{setView(nextView);if(nextView==="exam")setExamWeakTopics([]);if(nextView==="chat")focusChat();}}
      onNewChat={newChat}
      onSignOut={signOut}
      renderIcon={name=><Icon name={name}/>}
    />
    <section className="workspace">
      <header className="workspace-header">
        <div className="workspace-title"><h1>{view==="chat"?"Ask your notes":view==="exam"?"Exam":view==="gaps"?"Knowledge gaps":"Study library"}</h1>{view==="chat"&&<p>Answers come from your uploaded material, with sources.</p>}</div>
        <div className="header-controls">
          <label className="language-control"><span>Language</span><select value={responseLanguage} onChange={event=>setResponseLanguage(event.target.value as ResponseLanguage)} aria-label="Response language"><option value="auto">Auto detect</option><option value="English">English</option><option value="Telugu">Telugu</option><option value="Hindi">Hindi</option><option value="Tamil">Tamil</option></select></label>
          <ThemeToggle theme={theme} onToggle={toggleTheme}/>
        </div>
      </header>

      <ChatView
        key={conversationId}
        conversationId={conversationId}
        initialMessages={initialMessages}
        language={responseLanguage}
        statusMessage={status}
        uploading={uploading}
        onUpload={file=>upload(file,true)}
        onStatus={setStatus}
        onChatsChanged={refreshChats}
        onUploadPicker={()=>document.querySelector<HTMLButtonElement>(".composer-attach")?.click()}
        onPrompt={value=>setPrompt(value)}
        prompt={prompt}
        onPromptConsumed={()=>setPrompt("")}
        onAddGap={(question,answer,sources)=>void addToGaps(question,answer,sources)}
        renderIcon={name=><Icon name={name}/>}
        hidden={view!=="chat"}
      />

      {view==="library"&&<LibraryView
        documents={documents}
        chats={chats}
        onNewChat={newChat}
        onUpload={(_kind,file)=>{void upload(file,false,_kind);}}
        onOpenChat={id=>void openChat(id)}
        onRenameDocument={(item,name)=>renameItem(item,"library",name)}
        onRenameChat={(item,name)=>renameItem(item,"chat",name)}
        onDeleteDocument={item=>void deleteItem(item)}
        onDeleteChat={item=>void deleteChat(item)}
        renderIcon={name=><Icon name={name}/>}
      />}

      {view==="exam"&&<ExamView
        documents={documents}
        topics={topicMastery}
        gaps={knowledgeGaps}
        onTopicsChanged={refreshGaps}
        onExit={()=>setView("library")}
        onAskChat={openQuestionInChat}
        initialWeakTopics={examWeakTopics}
      />}
      {view==="gaps"&&<GapReport
        topics={topicMastery}
        gaps={knowledgeGaps}
        onStartFocusedExam={startFocusedExam}
        onOpenQuestion={openQuestionInChat}
      />}

      {isMobile&&<nav className="bottom-nav" aria-label="Mobile navigation">
        {([["chat","Ask"],["exam","Exam"],["gaps","Gaps"],["library","Library"]] as const).map(([target,label])=><button key={target} className={`nav-item-mobile ${view===target?"active":""}`} onClick={()=>{setView(target);if(target==="chat")focusChat();}} title={label}><span><Icon name={target}/></span><span>{label}</span></button>)}
      </nav>}
    </section>
  </main>;
}
