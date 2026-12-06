# Sistema Universal Time Tabling — UTT-ITIID

> Sistema inteligente para la generación automática de horarios del programa ITIID (Ingeniería en Tecnologías de la Información e Innovación Digital), Universidad Politécnica de Victoria — Cuatrimestre 2026-3.

## Descripción

El sistema combina:
- **OR-Tools CP-SAT** (motor exacto principal) con escenarios A/B/C y reprogramación mínima
- **Algoritmo Genético** (Seleccionables corridas por instancia, con reparación minima)
- **MRV + Hill Climbing** (backtracking heurístico con reinicios aleatorios)
- **LLM (Gemini / Ollama)** para extracción de preferencias (R5) y explicación de conflictos (R6)
- **Validador oficial** inmutable que actúa como árbitro

## Estructura de archivos

```
Universal_time_tabling/
├── 20263 PlaneaciónITIAula.xlsx          # Plantilla inicial
├── requirements.txt                      # Dependencias Python
├── app_streamlit.py                      # Interfaz web (Streamlit)
├── instrucciones.md                      # Este archivo
├── Presentacion_Final_UTT_ITIID.pptx     # Presentación final
├── Informe_Diseno_UTT_ITIID.docx         # Informe de diseño
├── Informe_Implementacion_UTT_ITIID.docx # Informe de implementación
├── Informe_Evaluacion_UTT_ITIID.docx     # Informe de evaluación
├── outputs/
│   ├── benchmark_results.json            # Resultados comparativos existentes
│   └── anonymization_map_PRIVATE.json    # Mapa local de anonimización
└── utt_system/
    ├── __init__.py
    ├── models.py                         # Esquema canónico JSON
    ├── data_loader.py                    # Importador Excel → JSON + anonimizador
    ├── validator.py                      # Validador Oficial (árbitro, inmutable)
    ├── solver_cpsat.py                   # Motor CP-SAT
    ├── solver_ga.py                      # Algoritmo Genético
    ├── solver_local.py                   # MRV + Hill Climbing
    ├── llm_engine.py                     # LLM Extractor + Explicador
    └── exporter.py                       # Exportación Excel/PDF en 4 vistas
```


## Requisitos

- Python 3.10 o superior
- Ver `requirements.txt` para dependencias

## Instalación

```bash
# 1. Clonar/descargar el proyecto
cd Universal_time_tablings

# 2. Crear entorno virtual
python3 -m venv venv
source venv/bin/activate       # Linux/macOS
# venv\Scripts\activate        # Windows

# 3. Instalar dependencias
pip install -r requirements.txt

# 4. (Opcional) Para LLM local — instalar Ollama y ejecutarlo aparte
#    https://ollama.com/
#    ollama pull gemma2

# 5. (Opcional) Para LLM en la nube — configurar clave de Gemini
export GEMINI_API_KEY="tu_clave_aqui"
```

## Uso rápido

### Lanzar la interfaz web

```bash
streamlit run app_streamlit.py
```

La app permite:
1. Cargar la plantilla Excel y detectar inconsistencias
2. Ver y aprobar/rechazar preferencias en español
3. Generar horarios con CP-SAT (escenarios A, B, C)
4. Generar horarios con idea a LLM
5. Generar horarios con Algoritmos evolutivos (población y limite de generación escogibles)
6. Solicitar reprogramación ante cambios imprevistos
7. Descargar Excel/PDF con las 4 vistas

## Instancias de prueba

| ID  | Instancia                     | Descripción                                                                                                                                                                     |
| --- | ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| I1  | ITC-2007                      | **Benchmark público ITC-2007**: instancia estándar de literatura usada para probar y validar el comportamiento básico de los algoritmos.                                        |
| I2  | 1 cuatrimestre ITIID          | <br>**1 cuatrimestre de ITIID** (cuatrimestre 4): caso pequeño con un horario manual de referencia.<br>                                                                         |
| I3  | Todos los cuatrimestres ITIID | **Todos los cuatrimestres de ITIID**: el caso completo del programa académico (la instancia real completa).                                                                     |
| I4  | Escenario de cambio           | **Escenario de cambio / perturbación**: prueba de reprogramación ante cambios imprevistos buscando la **mínima perturbación** respecto a un horario ya generado (`Cambios_I4`). |

## Resultados (resumen de incumplimientos)

| Método           | I1 Factible | I3 Factible | Penalización I3 | Tiempo I3 |
| ---------------- | ----------- | ----------- | --------------- | --------- |
| **CP-SAT (R2)**  | 0 duras     | 0 duras     | 6,267           | ~20 s     |
| GA (R3)          | 0 duras     | 86 duras    | 32,605+         | ~4 s      |
| MRV+HC (R4)      | 0 duras     | duras       | —               | ~3 s      |
| LLM Directo      | 34 duras    | 390 duras   | —               | <1 s      |
| Manual Histórico | —           | 188 duras   | 5,620           | —         |


## Pruebas de funcionalidad

### 1. Pantalla inicial y configuración de escenario
Carga de la plantilla Excel, selección de escenario (`C — Equilibrio`), motor (`CP-SAT (OR-Tools)`) y tiempo límite desde la barra lateral:

![Pantalla inicial de UTT-ITIID](img/1.png)

### 2. Ejecución de la optimización
Inicio del motor CP-SAT desde la pestaña **Optimización y Horario**:

![Ejecución de optimización con CP-SAT](img/2.png)

### 3. Resultado factible y tabla de horarios
Horario generado con **0 infracciones duras**, penalización blanda de **6,326** y código de colores por disponibilidad docente:

![Resultados factibles y horario generado](img/3.png)

### 4. Anonimización y exportación
Pestaña **Privacidad y Exportación** para generar la vista anonimizada y descargar los horarios en Excel o PDF (4 vistas):

![Pestaña de privacidad y exportación](img/4.png)

## Ética y privacidad

- Todos los nombres de docentes, grupos y aulas se **anonimizan automáticamente** antes de enviarse a la API de LLM.
- El mapa de reversión (`anonymization_map_PRIVATE.json`) permanece solo en entorno local y NO debe subirse a repositorios.
- El LLM **nunca decide** asignaciones; solo traduce lenguaje natural. Toda restricción extraída requiere aprobación humana.

## Información importante del documento informe de evaluación
### P1. ¿Un LLM puede generar por sí solo un horario válido?

No. Al pedirle el horario directamente al LLM, en todas las instancias cometió faltas obligatorias (34 a 62 faltas en I1 y más de 300 en I3), empeorando conforme crece el tamaño del problema. Por ello el LLM no debe asignar clases directamente.

### P2. ¿Qué tan bien convierte un LLM preferencias escritas en restricciones?

Muy bien. En las pruebas anotadas por el equipo obtuvo Precisión = 1.0, Recall = 1.0 y F1 = 1.0 al traducir peticiones en español a restricciones estructuradas. Aun así, se mantiene revisión humana obligatoria.

### P3. ¿Qué método da mejores horarios: CP-SAT, algoritmo genético o búsqueda local?

CP-SAT fue claramente el mejor método: fue el único que logró horarios 100% válidos (0 faltas obligatorias) en las cuatro instancias y con menor cantidad de huecos en ~20 segundos. El Algoritmo Genético y la Búsqueda Local fueron más rápidos, pero no lograron evitar faltas en las instancias completas de ITIID.

### P4. ¿Las explicaciones del LLM ayudan a entender los conflictos?

Las explicaciones generadas por R6 traducen los códigos técnicos del validador a lenguaje claro en español y proponen ajustes concretos. [Completar en la presentación final con la opinión de la coordinación o de otros equipos].

### 6. Justificación Final

Se recomienda utilizar OR-Tools CP-SAT en Escenario C (equilibrio) como motor principal de generación y reprogramación, apoyado por el LLM únicamente para capturar preferencias con validación humana y explicar conflictos.
## Referencias

- Alharbi, B. (2026). *Assessing the Effectiveness of LLMs as Autonomous Solvers for University Course Timetabling*. IAJIT, 23(5).
- Ceschia, S., Di Gaspero, L. & Schaerf, A. *Educational Timetabling: Problems, Benchmarks, and State-of-the-Art Results*.
- OR-Tools CP-SAT: https://developers.google.com/optimization
