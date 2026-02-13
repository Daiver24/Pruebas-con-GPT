# Sistema de Exámenes en Línea

Aplicación web en Flask con:

- Login/registro para **administrador/profesor** y **estudiante**.
- Creación de exámenes por el profesor:
  - Modo **personalizado/manual** con preguntas, opciones, respuesta correcta, puntaje e imagen por URL.
  - Modo **generado con IA** (plantilla base de preguntas).
- Gestión de exámenes: editar, publicar/despublicar.
- Estudiantes pueden iniciar y **entregar inmediatamente** al responder (no deben esperar el tiempo completo).
- Regla anti-trampa: si minimizan, cambian pestaña o salen de la página, el intento se **cancela automáticamente**.
- Calificación automática y exportación de notas a CSV.

## Ejecución

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Abrir `http://localhost:5000`.
