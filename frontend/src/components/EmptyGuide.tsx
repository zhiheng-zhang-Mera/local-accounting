import type { ReactNode } from 'react'

type Props = {
  title?: string
  description: string
  children?: ReactNode
}

/**
 * Consistent empty-state block: says what is currently empty, what information
 * the user needs to provide, and offers direct actions to create it.
 */
export default function EmptyGuide({ title = '目前为空', description, children }: Props) {
  return (
    <div className="empty-guide" role="status" aria-live="polite">
      <span className="empty-guide-mark" aria-hidden="true">空</span>
      <div className="empty-guide-body">
        <b>{title}</b>
        <p>{description}</p>
        {children && <div className="empty-guide-actions">{children}</div>}
      </div>
    </div>
  )
}
