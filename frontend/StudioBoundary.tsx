import { Component, type ReactNode } from 'react';

/** One mode failing must never take the whole app down with it. */
export default class StudioBoundary extends Component<{ children: ReactNode }, { error: string }> {
  state = { error: '' };

  static getDerivedStateFromError(error: Error) {
    return { error: error.message || 'حصل خطأ غير متوقع' };
  }

  render() {
    if (this.state.error) {
      return (
        <div className="m3d-notice warn" dir="rtl">
          الوضع ده وقع: {this.state.error}. جرّب وضع تاني، والباقي شغال عادي.
          <button className="btn tiny" onClick={() => this.setState({ error: '' })}>حاول تاني</button>
        </div>
      );
    }
    return this.props.children;
  }
}
