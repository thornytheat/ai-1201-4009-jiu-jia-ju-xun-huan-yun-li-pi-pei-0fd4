"""M7 搬运方式规划：整件整搬与拆运的规则契约。

业务规则（同路回收搬运清单）：
* 查询不再只按家具整件大小估算，每件家具在 ``whole``（整搬）与
  ``disassembled``（拆运）两种搬法之间由系统裁决。
* 拆运必须有住户同意；无同意不得派发拆卸工序（不能越权派工）。
* 拆运部件必须整套通过电梯、并装上同一辆车；容量（体积/质量）不足即拒绝该搬法。
* 拆装加搬运的上门工时不得超过约好的上门时段，否则该搬法不能签发。
* 两种搬法都赶得上预约时，由系统按“整搬省工时、拆运可多捎小件”的目标定案。
"""
from dataclasses import dataclass, field
from ..domain import InputError, integer, wording

MODE_WHOLE = 'whole'                 # 整搬
MODE_DISASSEMBLED = 'disassembled'   # 拆运

MODE_LABELS = {MODE_WHOLE: '整搬', MODE_DISASSEMBLED: '拆运'}

# 清单签发状态
SIGN_READY = 'ready-to-execute'      # 每条线都有已授权且通过硬闸门的搬法，可照单干
SIGN_MANUAL = 'manual-review'        # 存在阻塞线（待同意/容量/时段/通道），不能签发

# 原因码（与既有模块的 kebab-case 归因风格一致）
CONSENT_REQUIRED = 'disassembly-consent-required'
CONSENT_MISSING_SCOPE = 'resident-consent-not-granted'
ELEVATOR_WHOLE = 'whole-cannot-pass-elevator'
DOOR_WHOLE = 'whole-cannot-pass-vehicle-door'
ELEVATOR_PART = 'part-cannot-pass-elevator'
DOOR_PART = 'part-cannot-pass-vehicle-door'
CAPACITY_VOLUME = 'vehicle-volume-insufficient'
CAPACITY_MASS = 'vehicle-mass-insufficient'
CAPACITY = 'same-vehicle-capacity-exceeded'
TIME_EXCEEDED = 'on-site-window-exceeded'
MANIFEST_INVALID = 'invalid-disassembly-manifest'
DIMENSIONS_MISSING = 'pickup-requires-measured-dimensions'
HOLD_ACTIVE = 'active-withdrawal'

# 系统裁决理由
RATIONALE_WHOLE_ONLY = 'whole-only-mode-available'
RATIONALE_WHOLE_PREFERRED = 'whole-preferred-labor-saving'
RATIONALE_KNOCK_REQUIRED = 'knockdown-only-feasible-mode'
RATIONALE_KNOCK_CAPACITY_GAIN = 'knockdown-frees-capacity-for-small-items'
RATIONALE_KNOCK_OVERLOAD_RESCUE = 'knockdown-resolves-vehicle-capacity-overload'
RATIONALE_BLOCKED = 'no-authorized-feasible-mode'

RATIONALE_LABELS = {
    RATIONALE_WHOLE_ONLY: '只有整搬可行（无拆运清单或拆运未授权）',
    RATIONALE_WHOLE_PREFERRED: '两种搬法都赶得上时段，整搬更省上门工时，系统定整搬',
    RATIONALE_KNOCK_REQUIRED: '整件通道不可行，拆运是唯一可行搬法',
    RATIONALE_KNOCK_CAPACITY_GAIN: '拆运压缩体积后腾出容量，可整套多捎小件，系统定拆运',
    RATIONALE_KNOCK_OVERLOAD_RESCUE: '整件与同车货物合计超出单车容量，拆运后整套货物可同车装下',
    RATIONALE_BLOCKED: '没有已授权且通过硬闸门的搬法，转人工',
}


def boolean(value, label):
    if type(value) is not bool:
        raise InputError(f'{label}: expected boolean')
    return value


@dataclass(frozen=True)
class Part:
    """拆运清单中的一个部件（按数量计的单件规格）。"""
    name: str
    quantity: int
    volume_l: int
    mass_kg: int
    pass_cm: int

    @classmethod
    def parse(cls, raw, index):
        if not isinstance(raw, dict):
            raise InputError(f'disassembly parts[{index}]: expected object')
        name = wording(raw.get('name', ''), f'part name[{index}]', 100)
        if not name:
            raise InputError(f'disassembly parts[{index}]: name required')
        quantity = integer(raw.get('quantity', 1), f'part quantity[{index}]', 1, 99)
        volume = integer(raw.get('volume_l', 0), f'part volume[{index}]', 0, 100000)
        mass = integer(raw.get('mass_kg', 0), f'part mass[{index}]', 0, 10000)
        pass_cm = integer(raw.get('pass_cm', 0), f'part pass width[{index}]', 1, 400)
        if volume == 0 and mass == 0:
            raise InputError(f'part {name}: measured volume or mass required')
        return cls(name, quantity, volume, mass, pass_cm)

    @property
    def total_volume_l(self):
        return self.volume_l * self.quantity

    @property
    def total_mass_kg(self):
        return self.mass_kg * self.quantity

    @property
    def piece_count(self):
        return self.quantity


@dataclass(frozen=True)
class DisassemblySpec:
    """家具的拆运工艺与整套部件清单。"""
    parts: tuple[Part, ...]
    take_down_seconds: int
    assemble_seconds: int
    carry_seconds: int | None
    whole_carry_seconds: int | None
    consent_required: bool
    kind: str

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise InputError('disassembly: expected object')
        rows = raw.get('parts', [])
        if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
            raise InputError('disassembly parts: provide 1..64 parts')
        parts = tuple(Part.parse(row, index) for index, row in enumerate(rows))
        take_down = integer(raw.get('take_down_seconds', 0), 'take_down_seconds', 0, 86400)
        assemble = integer(raw.get('assemble_seconds', 0), 'assemble_seconds', 0, 86400)
        carry = raw.get('carry_seconds')
        carry_seconds = integer(carry, 'carry_seconds', 0, 86400) if carry is not None else None
        whole_carry = raw.get('whole_carry_seconds')
        whole_carry_seconds = (integer(whole_carry, 'whole_carry_seconds', 0, 86400)
                               if whole_carry is not None else None)
        consent_required = boolean(raw.get('consent_required', True), 'consent_required')
        kind = wording(raw.get('kind', 'cabinet'), 'disassembly kind', 40)
        return cls(parts, take_down, assemble, carry_seconds, whole_carry_seconds,
                   consent_required, kind)

    @property
    def part_count(self):
        return sum(part.piece_count for part in self.parts)

    @property
    def volume_l(self):
        return sum(part.total_volume_l for part in self.parts)

    @property
    def mass_kg(self):
        return sum(part.total_mass_kg for part in self.parts)

    @property
    def max_pass_cm(self):
        return max(part.pass_cm for part in self.parts)

    def knockdown_work_seconds(self, config):
        """拆运上门工时 = 拆卸 + （可能的）复原 + 整套部件搬运。"""
        carry = self.carry_seconds
        if carry is None:
            carry = self.part_count * config.part_carry_seconds_per_part
        return self.take_down_seconds + self.assemble_seconds + carry

    def whole_work_seconds(self, config, mass_kg):
        if self.whole_carry_seconds is not None:
            return self.whole_carry_seconds
        return config.whole_base_seconds + config.whole_per_kg_seconds * mass_kg


def disassembly_spec(record):
    """读取并解析记录 meta.disassembly；缺失返回 None，清单非法抛 InputError。"""
    raw = record.dimensions.get('disassembly')
    if raw is None:
        return None
    return DisassemblySpec.parse(raw)


@dataclass(frozen=True)
class MovingPlanConfig:
    large_volume_l: int
    whole_base_seconds: int
    whole_per_kg_seconds: int
    part_carry_seconds_per_part: int
    min_extra_items_to_switch: int

    @classmethod
    def parse(cls, raw):
        raw = raw if isinstance(raw, dict) else {}
        return cls(
            integer(raw.get('large_volume_l', 500), 'large_volume_l', 1, 100000),
            integer(raw.get('whole_base_seconds', 120), 'whole_base_seconds', 0, 86400),
            integer(raw.get('whole_per_kg_seconds', 2), 'whole_per_kg_seconds', 0, 600),
            integer(raw.get('part_carry_seconds_per_part', 45), 'part_carry_seconds_per_part', 0, 3600),
            integer(raw.get('min_extra_items_to_switch', 1), 'min_extra_items_to_switch', 1, 20),
        )

    def default_whole_work(self, mass_kg):
        return self.whole_base_seconds + self.whole_per_kg_seconds * mass_kg


@dataclass(frozen=True)
class Consent:
    """住户拆装同意：trip_wide 表示整趟授权；by_id 为按家具 id 的显式授权。"""
    trip_wide: bool
    by_id: frozenset[str]
    source: str

    def granted_for(self, record_key, spec):
        if not spec.consent_required:
            return True
        return self.trip_wide or record_key in self.by_id

    @classmethod
    def parse(cls, requirements):
        by_id = set()
        trip_wide = False
        source = ''
        for key in ('resident_consent', 'disassembly_consent'):
            if key in requirements:
                value = requirements[key]
                if type(value) is not bool:
                    raise InputError(f'{key}: expected boolean')
                if value:
                    trip_wide = True
                    source = key
        consent = requirements.get('consent')
        if consent is not None:
            if isinstance(consent, bool):
                if consent:
                    trip_wide = True
                    source = source or 'consent'
            elif isinstance(consent, dict):
                for record_id, granted in consent.items():
                    rid = wording(record_id, 'consent id', 80)
                    if type(granted) is not bool:
                        raise InputError("consent: values must be boolean")
                    if rid and granted:
                        by_id.add(rid)
                source = source or 'consent_map'
            elif isinstance(consent, list):
                for item in consent:
                    rid = wording(item, 'consent id', 80)
                    if rid:
                        by_id.add(rid)
                source = source or 'consent_list'
            else:
                raise InputError('consent: expected boolean, object or list')
        return cls(trip_wide, frozenset(by_id), source or ('trip-wide' if trip_wide else 'none'))


def appointment_window(query):
    """约好的上门时段：优先取未加弹性的原始窗口，其次取归一化窗口。"""
    requirements = query.loading_requirements
    pair = requirements.get('preferred_window') or requirements.get('window')
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        raise InputError('moving plan requires an appointment window')
    start = integer(pair[0], 'appointment start')
    stop = integer(pair[1], 'appointment stop')
    if stop <= start:
        raise InputError('appointment window must have positive duration')
    return start, stop


def vehicle_limits(query):
    requirements = query.loading_requirements
    return (integer(requirements.get('vehicle_volume', 3000), 'vehicle volume', 1, 100000),
            integer(requirements.get('vehicle_mass', 700), 'vehicle mass', 1, 10000),
            integer(requirements.get('door_width_cm', 120), 'vehicle door width', 1, 400),
            wording(requirements.get('vehicle_id', 'shared-vehicle'), 'vehicle id', 80))


@dataclass(frozen=True)
class ModeOption:
    mode: str
    available: bool
    reasons: tuple[str, ...]
    volume_l: int
    mass_kg: int
    pass_cm: int
    work_seconds: int
    consent_granted: bool = False
    parts: tuple[Part, ...] = ()

    def to_dict(self):
        return {'mode': self.mode, 'available': self.available, 'reasons': list(self.reasons),
                'volume_l': self.volume_l, 'mass_kg': self.mass_kg, 'pass_cm': self.pass_cm,
                'work_seconds': self.work_seconds, 'consent_granted': self.consent_granted,
                'part_count': sum(p.piece_count for p in self.parts)}


@dataclass
class LinePlan:
    record: object
    origin: str
    spec: DisassemblySpec | None
    whole: ModeOption
    knock: ModeOption | None
    chosen_mode: str | None = None
    included_extra: bool = False
    load_order: int = 0
    reasons: list[str] = field(default_factory=list)
    rationale: str = ''
    door_cm: int = 0
    vehicle_id: str = 'shared-vehicle'
    consent_source: str = 'none'
