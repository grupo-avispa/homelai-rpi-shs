#!/usr/bin/env python3
"""Script para cambiar la keyword de activación del sistema de reconocimiento de voz."""

import json
import os
import sys
from pathlib import Path

def get_keyword_path():
    """Obtiene la ruta del archivo keyword.json."""
    # Asume que el script está en scripts/ y keyword.json en config/
    script_dir = Path(__file__).parent
    keyword_path = script_dir.parent / "config" / "keyword.json"
    return keyword_path

def load_current_keyword():
    """Carga la keyword actual desde el archivo de configuración."""
    keyword_path = get_keyword_path()
    try:
        with open(keyword_path, "r", encoding="utf8") as f:
            data = json.load(f)
            return data.get("keyword", "oreja")
    except FileNotFoundError:
        print(f"⚠️  Archivo {keyword_path} no encontrado.")
        return None
    except json.JSONDecodeError:
        print(f"⚠️  Error al leer el archivo {keyword_path}. Formato JSON inválido.")
        return None

def save_keyword(new_keyword):
    """Guarda la nueva keyword en el archivo de configuración."""
    keyword_path = get_keyword_path()
    try:
        data = {"keyword": new_keyword}
        with open(keyword_path, "w", encoding="utf8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"❌ Error al guardar la keyword: {e}")
        return False

def main():
    """Función principal del script."""
    print("=" * 50)
    print("  Gestor de Keyword de Activación")
    print("=" * 50)
    print()
    
    # Mostrar keyword actual
    current_keyword = load_current_keyword()
    if current_keyword:
        print(f"📌 Keyword actual: '{current_keyword}'")
    else:
        print("⚠️  No se pudo cargar la keyword actual.")
        current_keyword = "oreja"
    
    print()
    
    # Solicitar nueva keyword
    if len(sys.argv) > 1:
        # Si se pasa como argumento
        new_keyword = sys.argv[1]
        print(f"🔄 Cambiando keyword a: '{new_keyword}'")
    else:
        # Si no, solicitar input
        print("Introduce la nueva keyword de activación")
        print("(deja en blanco para cancelar):")
        new_keyword = input("> ").strip()
        
        if not new_keyword:
            print("\n❌ Operación cancelada.")
            return
    
    # Validar que no esté vacía
    if not new_keyword:
        print("\n❌ La keyword no puede estar vacía.")
        return
    
    # Confirmar cambio
    print()
    print(f"Cambiando keyword:")
    print(f"  Anterior: '{current_keyword}'")
    print(f"  Nueva:    '{new_keyword}'")
    print()
    
    if len(sys.argv) == 1:  # Solo pedir confirmación si es interactivo
        confirm = input("¿Confirmar cambio? (s/n): ").strip().lower()
        if confirm not in ['s', 'si', 'sí', 'y', 'yes']:
            print("\n❌ Operación cancelada.")
            return
    
    # Guardar nueva keyword
    if save_keyword(new_keyword):
        print(f"\n✅ Keyword cambiada exitosamente a: '{new_keyword}'")
        print("\n⚠️  Recuerda reiniciar el sistema para aplicar los cambios.")
    else:
        print("\n❌ Error al cambiar la keyword.")
        sys.exit(1)

if __name__ == "__main__":
    main()
