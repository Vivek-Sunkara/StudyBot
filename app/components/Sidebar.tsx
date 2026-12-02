"use client";

import { useState } from "react";
import type { ReactNode } from "react";
import type { IconName } from "./types";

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
  currentChatTitle:string;
  userName:string;
  onNavigate:(view:WorkspaceView)=>void;
  onNewChat:()=>void;
  onSignOut:()=>void;
  renderIcon:(name:SidebarIconName)=>ReactNode;
};

const navigation:{view:WorkspaceView;label:string;icon:SidebarIconName}[]=[
  {view:"chat",label:"Ask",icon:"chat"},
  {view:"exam",label:"Exam",icon:"exam"},
  {view:"gaps",label:"Knowledge gaps",icon:"gaps"},
  {view:"library",label:"Library",icon:"library"},
];

function documentType(document:SidebarDocument) {
  if(document.kind==="image")return "IMG";
  if(document.kind==="video")return "VID";
  return document.file_type.replace(".","").toUpperCase()||"FILE";
}

export function Sidebar({view,documents,currentChatTitle,userName,onNavigate,onNewChat,onSignOut,renderIcon}:Props) {
  const [documentsOpen,setDocumentsOpen]=useState(false);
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
    <section className="current-chat">
      <span className="nav-label">Current chat</span>
      <div className="current-chat-heading">
        <div><strong title={currentChatTitle}>{currentChatTitle}</strong><small>{documents.length} document{documents.length===1?"":"s"} uploaded</small></div>
        <button className="current-chat-toggle" type="button" aria-label={documentsOpen?"Hide chat documents":"Show chat documents"} aria-expanded={documentsOpen} onClick={()=>setDocumentsOpen(open=>!open)}>{renderIcon("chevron")}</button>
      </div>
      {documentsOpen&&<div className="current-chat-documents">
        {documents.length?documents.map(document=><div className="current-chat-document" key={document.id}>
          <span className={`document-type-badge ${documentType(document).toLowerCase()}`}>{documentType(document)}</span>
          <div><strong title={document.filename}>{document.filename}</strong><small>{document.chunks} chunks</small></div>
        </div>):<p className="current-chat-empty">Upload material to see it here.</p>}
        <small className="current-chat-hint">Also accepts TXT, MD, CSV, images, and video</small>
      </div>}
    </section>
    <div className="sidebar-bottom">
      <div className="profile">
        <div className="profile-avatar">{userName.trim().charAt(0).toUpperCase()||"S"}</div>
        <div className="profile-details"><strong>{userName}</strong><button type="button" onClick={onSignOut}>Log out</button></div>
      </div>
    </div>
  </aside>;
}
