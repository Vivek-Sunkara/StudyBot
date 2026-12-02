"use client";

import { useState } from "react";
import type { ReactNode } from "react";
import type { Conversation, IconName } from "./types";

export type WorkspaceView = "chat"|"exam"|"gaps"|"library";
export type SidebarIconName = IconName;
export type SidebarDocument = {
  id:number|string;
  filename:string;
  file_type:string;
  kind:string;
  chunks:number;
};

type Props = {
  view:WorkspaceView;
  documents:SidebarDocument[];
  chats:Conversation[];
  currentConversationId:string;
  userName:string;
  onNavigate:(view:WorkspaceView)=>void;
  onNewChat:()=>void;
  onOpenChat:(id:string)=>void;
  onRenameChat:(chat:Conversation,name:string)=>Promise<boolean>;
  onSignOut:()=>void;
  renderIcon:(name:SidebarIconName)=>ReactNode;
};

const navigation:{view:WorkspaceView;label:string;icon:SidebarIconName}[]=[
  {view:"chat",label:"Ask",icon:"chat"},
  {view:"exam",label:"Exam",icon:"exam"},
  {view:"gaps",label:"Knowledge gaps",icon:"gaps"},
  {view:"library",label:"Library",icon:"library"},
];

export function Sidebar({
  view,documents,chats,currentConversationId,userName,onNavigate,onNewChat,onOpenChat,
  onRenameChat,onSignOut,renderIcon,
}:Props) {
  const [expandedChats,setExpandedChats]=useState<Record<string,boolean>>({});
  const [chatFiles,setChatFiles]=useState<Record<string,SidebarDocument[]>>({});
  const [loadingChat,setLoadingChat]=useState<string|null>(null);
  const [historyError,setHistoryError]=useState<string|null>(null);
  const [editingChatId,setEditingChatId]=useState<string|null>(null);
  const [editingName,setEditingName]=useState("");
  const [savingChat,setSavingChat]=useState(false);

  async function toggleChatHistory(chat:Conversation) {
    const opening=!expandedChats[chat.id];
    setExpandedChats(current=>({...current,[chat.id]:opening}));
    if(!opening)return;
    setLoadingChat(chat.id);
    setHistoryError(null);
    try {
      const response=await fetch(`/api/chats/${encodeURIComponent(chat.id)}/documents`);
      if(!response.ok)throw new Error("Could not load files for this chat.");
      const data=await response.json();
      const files:SidebarDocument[]=(Array.isArray(data)?data:[])
        .filter((file:{id?:number|string;filename?:string;file_type?:string;kind?:string;chunks?:number})=>
          typeof file.filename==="string")
        .map((file:{id:number|string;filename:string;file_type?:string;kind?:string;chunks?:number})=>({
          id:file.id,
          filename:file.filename,
          file_type:file.file_type||"",
          kind:file.kind||"document",
          chunks:file.chunks||0,
        }));
      setChatFiles(current=>({...current,[chat.id]:files}));
    } catch {
      setHistoryError(chat.id);
    } finally {
      setLoadingChat(null);
    }
  }

  async function saveChatName(chat:Conversation) {
    if(!editingName.trim()||savingChat)return;
    setSavingChat(true);
    try {
      if(await onRenameChat(chat,editingName))setEditingChatId(null);
    } finally {
      setSavingChat(false);
    }
  }

  return <aside className="sidebar">
    <div className="sidebar-brand">
      <div className="logo-orbit"><span>S</span></div>
      <div><strong>StudyRAG</strong><small>Midnight Scholar</small></div>
    </div>
    <button className="new-chat" onClick={onNewChat}><span>＋</span> New chat</button>
    <nav className="nav-group blueprint-nav" aria-label="StudyRAG navigation">
      {navigation.map(item=><button
        className={`nav-item ${view===item.view?"active":""}`}
        key={item.view}
        onClick={()=>onNavigate(item.view)}
        aria-current={view===item.view?"page":undefined}
      ><span>{renderIcon(item.icon)}</span>{item.label}{item.view==="library"&&<em>{documents.length}</em>}</button>)}
    </nav>
    <section className="chat-history-sidebar">
      <span className="nav-label">Chat history</span>
      <div className="chat-history-sidebar-list">
        {chats.map(chat=><article className={`history-entry ${chat.id===currentConversationId?"active":""}`} key={chat.id}>
          <div className="history-entry-heading">
            {editingChatId===chat.id
              ?<input
                className="rename-input history-rename-input"
                aria-label={`New name for ${chat.title}`}
                value={editingName}
                onChange={event=>setEditingName(event.target.value)}
                onKeyDown={event=>{if(event.key==="Enter")void saveChatName(chat);if(event.key==="Escape")setEditingChatId(null);}}
                autoFocus
              />
              :<button type="button" className="history-chat-open" onClick={()=>onOpenChat(chat.id)} title={`Open ${chat.title}`}>
                <strong>{chat.title}</strong>
              </button>}
            {editingChatId===chat.id
              ?<><button className="history-entry-action" type="button" disabled={savingChat} onClick={()=>void saveChatName(chat)} title="Save chat name" aria-label="Save chat name">✓</button><button className="history-entry-action" type="button" onClick={()=>setEditingChatId(null)} title="Cancel rename" aria-label="Cancel rename">×</button></>
              :<button className="history-entry-action" type="button" onClick={()=>{setEditingChatId(chat.id);setEditingName(chat.title);}} title={`Rename ${chat.title}`} aria-label={`Rename ${chat.title}`}>✎</button>}
            <button
              className="history-entry-toggle"
              type="button"
              aria-label={expandedChats[chat.id]?`Hide files for ${chat.title}`:`Show files for ${chat.title}`}
              aria-expanded={Boolean(expandedChats[chat.id])}
              onClick={()=>void toggleChatHistory(chat)}
            >{renderIcon("chevron")}</button>
          </div>
          {expandedChats[chat.id]&&<div className="history-entry-details">
            {loadingChat===chat.id?<p className="history-empty">Loading files…</p>
              :historyError===chat.id?<p className="history-empty" role="alert">Could not load files.</p>
                :chatFiles[chat.id]?.length
                  ?<div className="history-file-list">{chatFiles[chat.id].map(file=><div className="history-file" key={String(file.id)}>
                    <span>{renderIcon("document")}</span><small title={file.filename}>{file.filename}</small>
                  </div>)}</div>
                  :<p className="history-empty">No files uploaded to this chat yet.</p>}
          </div>}
        </article>)}
        {!chats.length&&<p className="history-empty">Your conversations will appear here.</p>}
      </div>
    </section>
    <div className="sidebar-bottom">
      <div className="profile">
        <div className="profile-avatar">{userName.trim().charAt(0).toUpperCase()||"S"}</div>
        <div className="profile-details"><strong>{userName}</strong><button type="button" onClick={onSignOut}>Log out</button></div>
      </div>
    </div>
  </aside>;
}
