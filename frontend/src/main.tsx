import { createRoot } from 'react-dom/client';
import { Workbench } from './copilot-workbench';
import './styles.css';
import './copilot.css';

createRoot(document.getElementById('root')!).render(<Workbench />);
