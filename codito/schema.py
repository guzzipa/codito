"""Esquema canónico de Codito.

Todo lo que entra (scrapers, PDFs, feeds) se normaliza a `Promo`.
Diseño: las condiciones de *quién* puede usar la promo (banco, red, tipo de
tarjeta, billetera, membresía) son listas; lista vacía = sin restricción.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class Rubro(str, Enum):
    supermercados = "supermercados"
    combustible = "combustible"
    gastronomia = "gastronomia"
    farmacias = "farmacias"
    indumentaria = "indumentaria"
    electro = "electro"
    hogar = "hogar"
    turismo = "turismo"
    entretenimiento = "entretenimiento"
    transporte = "transporte"
    deportes = "deportes"
    educacion = "educacion"
    salud_belleza = "salud_belleza"
    mascotas = "mascotas"
    jugueterias_librerias = "jugueterias_librerias"
    otros = "otros"


class TipoBeneficio(str, Enum):
    descuento = "descuento"          # se aplica en caja
    reintegro = "reintegro"          # vuelve después
    cuotas = "cuotas"                # cuotas sin interés, sin % de ahorro
    dos_por_uno = "2x1"
    otro = "otro"


class PeriodoTope(str, Enum):
    compra = "compra"
    dia = "dia"
    semana = "semana"
    mes = "mes"
    vigencia = "vigencia"


class Canal(str, Enum):
    presencial = "presencial"
    online = "online"


DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


class Promo(BaseModel):
    id: str = Field(description="Id estable: <fuente>:<slug>")
    fuente: str = Field(description="Id de la fuente en sources.yaml")
    titulo: str
    comercio: str = Field(description="Nombre del comercio o 'Comercios adheridos'")
    rubro: Rubro = Rubro.otros
    tipo: TipoBeneficio = TipoBeneficio.descuento
    porcentaje: Optional[float] = Field(None, ge=0, le=100)
    cuotas_sin_interes: Optional[int] = Field(None, ge=0, le=36)

    # Días válidos (0=lunes ... 6=domingo). Vacío = todos los días.
    dias: list[int] = Field(default_factory=list)
    vigencia_desde: Optional[date] = None
    vigencia_hasta: Optional[date] = None

    tope_monto: Optional[float] = Field(None, ge=0, description="ARS. None = sin tope")
    tope_periodo: Optional[PeriodoTope] = None
    compra_minima: Optional[float] = Field(None, ge=0)

    # Requisitos de medio de pago. Vacío = sin restricción en esa dimensión.
    emisores: list[str] = Field(default_factory=list, description="bancos/emisores: galicia, bbva, naranjax...")
    redes: list[str] = Field(default_factory=list, description="visa, mastercard, amex, cabal")
    tipos_tarjeta: list[str] = Field(default_factory=list, description="credito, debito, prepaga")
    billeteras: list[str] = Field(default_factory=list, description="modo, mercadopago, cuentadni... (pagar vía)")
    membresias: list[str] = Field(default_factory=list, description="clarin365, clublanacion, sportclub...")
    segmentos: list[str] = Field(default_factory=list, description="eminent, black, jubilados... (info)")

    canales: list[Canal] = Field(default_factory=list)
    zonas: list[str] = Field(default_factory=list, description="vacío = todo el país")
    acumulable: Optional[bool] = Field(None, description="Se suma con otras promos. None = no informado")

    url: Optional[str] = None
    condiciones: Optional[str] = Field(None, description="Resumen breve de letra chica")
    verificada: bool = Field(False, description="True si todos los campos clave vienen de la fuente oficial")
    demo: bool = Field(False, description="Datos sintéticos para desarrollo")
    visto: Optional[date] = Field(None, description="Último día en que el crawler la encontró en la fuente oficial")

    @field_validator("dias")
    @classmethod
    def _dias_validos(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("dias debe estar entre 0 (lunes) y 6 (domingo)")
        return sorted(set(v))

    @field_validator("emisores", "redes", "tipos_tarjeta", "billeteras", "membresias", "segmentos", "zonas")
    @classmethod
    def _lower(cls, v: list[str]) -> list[str]:
        return [x.strip().lower() for x in v if x and x.strip()]

    def dias_texto(self) -> str:
        if not self.dias:
            return "todos los días" if (self.verificada or self.demo) else "días a confirmar"
        if len(self.dias) == 7:
            return "todos los días"
        if self.dias == [0, 1, 2, 3, 4]:
            return "de lunes a viernes"
        if self.dias == [5, 6]:
            return "fines de semana"
        return ", ".join(DIAS[d] for d in self.dias)


class Instrumento(BaseModel):
    """Una tarjeta/cuenta del usuario."""
    emisor: str
    red: Optional[str] = None
    tipo: Optional[str] = None  # credito / debito / prepaga
    segmentos: list[str] = Field(default_factory=list)

    def etiqueta(self) -> str:
        nombres = {"bbva": "BBVA", "icbc": "ICBC", "uala": "Ualá", "naranjax": "Naranja X", "nacion": "Nación",
                   "amex": "Amex", "credito": "crédito", "debito": "débito"}
        partes = [nombres.get(self.emisor, self.emisor.title())]
        if self.red:
            partes.append(nombres.get(self.red, self.red.title()))
        if self.tipo:
            partes.append(nombres.get(self.tipo, self.tipo))
        return " ".join(partes)


class Perfil(BaseModel):
    """Lo que el usuario tiene: tarjetas, billeteras y membresías."""
    instrumentos: list[Instrumento] = Field(default_factory=list)
    billeteras: list[str] = Field(default_factory=list)
    membresias: list[str] = Field(default_factory=list)
    segmentos: list[str] = Field(default_factory=list, description="jubilados, plan sueldo, black, eminent, selecta...")
    zona: Optional[str] = None  # provincia; None se asume CABA/AMBA
    favoritos: list[str] = Field(default_factory=list, description="ids de promos guardadas")
    aviso_semanal: bool = Field(False, description="Quiere el mail semanal con sus mejores promos")
