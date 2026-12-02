"use client";

import { useEffect, useMemo, useState } from "react";
import { GapReport } from "./GapReport";
import { KnowledgeMap } from "./KnowledgeMap";
import type { Exam, ExamQuestion, KnowledgeDocument, KnowledgeGap, TopicMastery } from "./types";

type Props={
  documents:KnowledgeDocument[];
  topics:TopicMastery[];
  gaps:KnowledgeGap[];
  onTopicsChanged:()=>Promise<void>;
  onExit:()=>void;
  onAskChat:(question:string)=>void;
  initialWeakTopics:string[];
};
type AnswerResult={correct:boolean;correctIndex:number;explanation:string;source:ExamQuestion["source"]};

function formatTime(seconds:number) {
  return `${Math.floor(seconds/60).toString().padStart(2,"0")}:${(seconds%60).toString().padStart(2,"0")}`;
}

export function ExamView({
  documents,topics,gaps,onTopicsChanged,onExit,onAskChat,initialWeakTopics,
}:Props) {
  const availableDocuments=useMemo(()=>documents.filter(document=>
    document.kind==="document"&&document.chunks>0&&!document.filename.toLowerCase().endsWith(".csv")
  ),[documents]);
  const [selectedDocuments,setSelectedDocuments]=useState<string[]>([]);
  const [questionsPerTopic,setQuestionsPerTopic]=useState(5);
  const [timerEnabled,setTimerEnabled]=useState(false);
  const [remainingSeconds,setRemainingSeconds]=useState(15*60);
  const [exam,setExam]=useState<Exam|null>(null);
  const [questionIndex,setQuestionIndex]=useState(0);
  const [selectedOption,setSelectedOption]=useState<number|null>(null);
  const [confidence,setConfidence]=useState<"guess"|"unsure"|"sure">("unsure");
  const [answer,setAnswer]=useState<AnswerResult|null>(null);
  const [answered,setAnswered]=useState<Record<number,AnswerResult>>({});
  const [loading,setLoading]=useState(false);
  const [generationSeconds,setGenerationSeconds]=useState(0);
  const [savingAnswer,setSavingAnswer]=useState(false);
  const [error,setError]=useState("");
  const [completed,setCompleted]=useState(false);
  const [mapLoading,setMapLoading]=useState(false);
  const [weakTopics,setWeakTopics]=useState<string[]>(initialWeakTopics);
  const [documentsInitialized,setDocumentsInitialized]=useState(false);

  useEffect(()=>{
    setWeakTopics(initialWeakTopics);
    if(initialWeakTopics.length){
      setSelectedDocuments(availableDocuments.slice(0,10).map(document=>String(document.id)));
      setDocumentsInitialized(true);
    }
  },[initialWeakTopics,availableDocuments]);
  useEffect(()=>{
    if(!documentsInitialized&&availableDocuments.length&&!exam){
      setSelectedDocuments(availableDocuments.slice(0,10).map(document=>String(document.id)));
      setDocumentsInitialized(true);
    }
  },[availableDocuments,documentsInitialized,exam]);
  useEffect(()=>{
    if(!exam||completed||!timerEnabled)return;
    const timer=window.setInterval(()=>{
      setRemainingSeconds(current=>{
        if(current<=1){setCompleted(true);return 0;}
        return current-1;
      });
    },1000);
    return ()=>window.clearInterval(timer);
  },[exam,completed,timerEnabled]);
  useEffect(()=>{
    if(!loading){setGenerationSeconds(0);return;}
    const timer=window.setInterval(()=>setGenerationSeconds(seconds=>seconds+1),1000);
    return ()=>window.clearInterval(timer);
  },[loading]);

  const currentQuestion=exam?.questions[questionIndex];
  const correctCount=Object.values(answered).filter(item=>item.correct).length;
  const answeredCount=Object.keys(answered).length;
  const progress=exam?Math.round(((questionIndex+(answer?1:0))/exam.questions.length)*100):0;

  async function generate(weak=weakTopics) {
    if(!selectedDocuments.length){setError("Select at least one indexed text document.");return;}
    setLoading(true);setError("");setCompleted(false);setExam(null);setAnswered({});
    try {
      const response=await fetch("/api/exams/generate",{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({documentIds:selectedDocuments,questionsPerTopic,weakTopics:weak}),
      });
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(data.detail||"Exam generation failed");
      setExam(data as Exam);setQuestionIndex(0);setSelectedOption(null);setAnswer(null);
      setRemainingSeconds(15*60);
    } catch(cause) {
      setError(cause instanceof Error?cause.message:"Exam generation failed");
    } finally {
      setLoading(false);
    }
  }

  async function submitAnswer() {
    if(!exam||!currentQuestion||selectedOption===null||savingAnswer)return;
    setSavingAnswer(true);setError("");
    try {
      const response=await fetch(`/api/exams/${encodeURIComponent(exam.id)}/answers`,{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({
          question_index:questionIndex,
          selected_index:selectedOption,
          confidence,
        }),
      });
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(data.detail||"Could not save your answer.");
      const outcome:AnswerResult={
        correct:Boolean(data.correct),
        correctIndex:Number(data.correctIndex),
        explanation:String(data.explanation),
        source:data.source,
      };
      setAnswer(outcome);
      setAnswered(current=>({...current,[questionIndex]:outcome}));
      setMapLoading(true);
      try {
        await onTopicsChanged();
      } catch(cause) {
        setError(cause instanceof Error?`Answer saved, but ${cause.message}`:"Answer saved, but topic mastery could not be refreshed.");
      }
    } catch(cause) {
      setError(cause instanceof Error?cause.message:"Could not save your answer.");
    } finally {
      setMapLoading(false);setSavingAnswer(false);
    }
  }

  function nextQuestion() {
    if(!exam)return;
    if(questionIndex+1>=exam.questions.length){setCompleted(true);return;}
    setQuestionIndex(index=>index+1);setSelectedOption(null);setConfidence("unsure");setAnswer(null);
  }

  function startReview(selectedTopics=topics.filter(topic=>topic.level!=="Strong").map(topic=>topic.topic)) {
    if(!selectedTopics.length){setError("There are no weak topics to retest yet.");return;}
    setWeakTopics(selectedTopics);
    setCompleted(false);
    void generate(selectedTopics);
  }

  if(completed&&exam)return <div className="exam-complete">
    <button className="exam-exit-button" onClick={onExit}>← Exit exam</button>
    <GapReport
      topics={topics}
      gaps={gaps}
      examResult={{title:exam.title,correct:correctCount,total:exam.questions.length}}
      onStartFocusedExam={startReview}
      onOpenQuestion={onAskChat}
    />
  </div>;

  if(!exam)return <section className="exam-setup">
    <div className="exam-setup-main">
      <div className="exam-setup-heading"><span className="nav-label">PRACTICE FROM YOUR MATERIAL</span><h2>Create a document-based exam</h2><p>Questions and explanations are generated only from retrieved chunks in your selected files.</p></div>
      {weakTopics.length>0&&<div className="focused-exam-notice"><strong>Focused retest</strong><span>Prioritizing {weakTopics.join(", ")}</span><button type="button" onClick={()=>setWeakTopics([])}>Clear</button></div>}
      <fieldset className="exam-document-picker"><legend>Choose up to 10 study documents</legend>
        {availableDocuments.length?availableDocuments.map(document=>{
          const id=String(document.id);
          return <label className="exam-document-option" key={id}>
            <input type="checkbox" checked={selectedDocuments.includes(id)} disabled={!selectedDocuments.includes(id)&&selectedDocuments.length>=10} onChange={event=>setSelectedDocuments(current=>event.target.checked?[...current,id]:current.filter(value=>value!==id))}/>
            <span className="exam-document-icon">PDF</span>
            <span><strong>{document.filename}</strong><small>{document.chunks} indexed chunks</small></span>
          </label>;
        }):<p className="exam-empty-state">Upload a PDF, DOCX, TXT, or MD study document in the library before creating an exam.</p>}
      </fieldset>
      <div className="exam-settings">
        <label>Questions per topic<select value={questionsPerTopic} onChange={event=>setQuestionsPerTopic(Number(event.target.value))}>{[5,6,7,8,9,10].map(count=><option key={count} value={count}>{count} questions</option>)}</select></label>
        <label className="exam-timer-setting"><input type="checkbox" checked={timerEnabled} onChange={event=>setTimerEnabled(event.target.checked)}/> Add a 15-minute timer</label>
      </div>
      {error&&<p className="exam-error" role="alert">{error}</p>}
      <button type="button" className="exam-primary-button" disabled={loading||!availableDocuments.length} onClick={()=>void generate()}>{loading?`Generating topic batches · ${generationSeconds}s`:"Generate practice exam"}</button>
      {loading&&<p className="exam-grounding-note" role="status" aria-live="polite">Identifying document topics and generating grounded questions. Larger exams may take longer.</p>}
      <small className="exam-grounding-note">The exam covers every major topic found in your selected documents, with a source and page for each question.</small>
    </div>
    {topics.length>0&&<KnowledgeMap topics={topics} loading={mapLoading} onStartReview={()=>startReview()}/>}
  </section>;

  if(!currentQuestion)return null;
  return <section className="exam-active-layout">
    <div className="exam-active-main">
      <header className="exam-header">
        <div className="exam-header-top"><div><span className="nav-label">DOCUMENT PRACTICE</span><h2>{exam.title}</h2></div><div className="exam-header-actions">{timerEnabled&&<span className={`exam-timer ${remainingSeconds<120?"urgent":""}`} aria-live="polite">◷ {formatTime(remainingSeconds)}</span>}<button type="button" className="exam-exit-button" onClick={onExit}>Exit</button></div></div>
        <div className="exam-progress-label"><span>Question {questionIndex+1} of {exam.questions.length}</span><span>{progress}% complete</span></div>
        <div className="mastery-track exam-progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}><span style={{width:`${progress}%`}}/></div>
      </header>
      <article className="exam-question-card">
        <div className="exam-question-meta"><span className="exam-topic-tag">{currentQuestion.topic}</span><span>{currentQuestion.source.document} · Page {currentQuestion.source.page}</span></div>
        <h3>{currentQuestion.prompt}</h3>
        <fieldset className="exam-options"><legend className="sr-only">Choose one answer</legend>{currentQuestion.options.map((option,index)=>{
          const isCorrect=answer?.correctIndex===index;
          const isWrong=answer&&selectedOption===index&&!answer.correct;
          return <button
            type="button"
            className={`exam-option ${selectedOption===index?"selected":""} ${answer&&isCorrect?"correct":""} ${isWrong?"wrong":""}`}
            key={`${index}-${option}`}
            aria-pressed={selectedOption===index}
            disabled={Boolean(answer)}
            onClick={()=>setSelectedOption(index)}
          ><span>{String.fromCharCode(65+index)}</span>{option}</button>;
        })}</fieldset>
        {!answer&&<div className="confidence-selector"><span>How confident are you?</span><div role="group" aria-label="Select your confidence">{(["guess","unsure","sure"] as const).map(value=><button type="button" key={value} className={confidence===value?"selected":""} aria-pressed={confidence===value} onClick={()=>setConfidence(value)}>{value==="guess"?"Guess":value==="unsure"?"Unsure":"Sure"}</button>)}</div></div>}
        {answer&&<section className={`exam-feedback ${answer.correct?"correct":"wrong"}`} aria-live="polite">
          <strong>{answer.correct?"Correct answer":"Not quite — review this topic"}</strong>
          <p>{answer.explanation}</p>
          <span>Source: {answer.source.document}, page {answer.source.page}, relevance score {Number(answer.source.score).toFixed(2)}</span>
        </section>}
        {error&&<p className="exam-error" role="alert">{error}</p>}
        <div className="exam-question-actions">
          {!answer?<button type="button" className="exam-primary-button" disabled={selectedOption===null||savingAnswer} onClick={()=>void submitAnswer()}>{savingAnswer?"Saving answer…":"Check answer"}</button>:<>
            <button type="button" className="exam-secondary-button" onClick={()=>onAskChat(`Explain the answer to “${currentQuestion.prompt}” using ${answer.source.document}, page ${answer.source.page}.`)}>Ask about this in chat</button>
            <button type="button" className="exam-primary-button" onClick={nextQuestion}>{questionIndex+1===exam.questions.length?"View results":"Next question"}</button>
          </>}
        </div>
      </article>
    </div>
    <KnowledgeMap topics={topics} loading={mapLoading} onStartReview={()=>startReview()}/>
  </section>;
}
