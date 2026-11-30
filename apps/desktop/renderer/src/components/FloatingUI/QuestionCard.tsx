import React, { useState, type FormEvent } from 'react'
import type { UserQuestion } from '../../types/global'
import './QuestionCard.css'

interface Props {
  question: UserQuestion
  onAnswer: (requestId: string, key: string, text?: string) => void
}

export default function QuestionCard({ question, onAnswer }: Props) {
  const [freeText, setFreeText] = useState('')
  const choices = question.options.filter((option) => !option.free_text)
  const freeOption = question.options.find((option) => option.free_text)

  const submitFreeText = (event: FormEvent) => {
    event.preventDefault()
    if (!freeOption || !freeText.trim()) return
    onAnswer(question.id, freeOption.key, freeText.trim())
  }

  return (
    <section className="question-card" aria-label="Choose how to continue">
      <header className="question-card__header">
        <span className="question-card__eyebrow">HELIX · ¿cómo quieres continuar?</span>
        {question.origin === 'subagent' && (
          <span className="question-card__origin">
            Pregunta de un subagente · revisión del orquestador/padre
          </span>
        )}
        <h3 className="question-card__question">{question.question}</h3>
      </header>

      <div className="question-card__options">
        {choices.map((option) => (
          <button
            key={option.key}
            type="button"
            className="question-card__option"
            onClick={() => onAnswer(question.id, option.key, option.label)}
          >
            <span className="question-card__key">opción {option.key}:</span>{' '}
            <span className="question-card__label">{option.label}</span>
          </button>
        ))}
      </div>

      {freeOption && (
        <form className="question-card__free" onSubmit={submitFreeText}>
          <label htmlFor={`question-free-${question.id}`}>
            <span className="question-card__key">opción {freeOption.key}:</span>{' '}
            <span className="question-card__label">{freeOption.label}</span>
          </label>
          <div className="question-card__free-row">
            <input
              id={`question-free-${question.id}`}
              type="text"
              value={freeText}
              maxLength={4000}
              placeholder="Escribe tu respuesta…"
              onChange={(event) => setFreeText(event.target.value)}
            />
            <button type="submit" disabled={!freeText.trim()}>
              Enviar
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
