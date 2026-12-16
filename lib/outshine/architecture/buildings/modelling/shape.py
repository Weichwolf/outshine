"""Fluent building operations on immutable geometry and placement."""

from dataclasses import dataclass, replace

from .shape_data import ShapeData


@dataclass(frozen=True)
class Shape(ShapeData):
    def setup_projection(self,index,axes,width,height,width_offset=0.,height_offset=0.,uw_factor=0.):
        from .projection import setup
        return setup(self,index,axes,width,height,width_offset,height_offset,uw_factor)

    def project_uv(self,index):
        from .projection import project
        return project(self,index)

    def texture(self,value):
        from .texture import texture
        return texture(self,value)

    @classmethod
    def from_polygon(cls,polygon,elevation=0.,material=1,tags=()):
        from .faces import polygon_faces
        return cls.from_faces(*polygon_faces(polygon,elevation,material,tags))

    @classmethod
    def from_faces(cls,vertices,faces,scope=None,vertex_normals=None):
        return cls._from_faces(vertices,faces,scope,vertex_normals)

    @classmethod
    def _from_faces(cls,vertices,faces,scope=None,vertex_normals=None,*,allow_warped=False):
        from .faces import compile_faces
        mesh, topology = compile_faces(vertices, faces, vertex_normals, allow_warped)
        return cls.from_mesh(mesh, scope, topology)

    @classmethod
    def _from_wire(cls,vertices,elements,normals,scope):
        from .wire import compile_wire
        mesh,edges,points=compile_wire(vertices,elements,normals)
        return cls.from_mesh(mesh,scope,edges=edges,points=points)

    @classmethod
    def from_edges(cls,vertices,edges,normals,scope=None):
        return cls._from_wire(vertices,edges,normals,scope)

    @classmethod
    def from_points(cls,vertices,points,normals,scope=None):
        return cls._from_wire(vertices,points,normals,scope)

    def extrude(self,distance,mode='face.normal'):
        from .channels import additional_channels
        if additional_channels(self.geometry):raise NotImplementedError('Extrusion of additional vertex channels remains pending')
        from .extrude import extrude
        from .uv import inherit_primary
        return inherit_primary(extrude(self,distance,mode),self)

    def offset(self,distance,keep=None):
        from .offset import offset
        return offset(self,distance,keep)

    def roof_shed(self,value,index=0,mode='byAngle'):
        from .roof_shed import roof_shed
        return roof_shed(self,value,index,mode)

    def roof_ridge(self,value,mode='byAngle'):
        from .roof_ridge import roof_ridge
        return roof_ridge(self,value,mode)

    def roof_hip(self,value,mode='byAngle',overhang=0.,even=False,limits=None,max_cells=65536,prepared_plans=None,*,shell_depth_m=.1):
        from .roof_hip import roof_hip
        return roof_hip(self,value,mode,overhang,even,limits,max_cells,prepared_plans,shell_depth_m=shell_depth_m)

    def insert(self,asset,mode='alignSizeAndPosition',cleanup='noCleanup'):
        from .insert import insert
        return insert(self,asset,mode,cleanup)

    def color(self,*values):
        from .material import color
        return color(self,*values)

    def set_material(self,values):
        from .material import set_material
        return set_material(self,values)

    def get_material(self,source='used',mode='changed'):
        from .material import get_material
        return get_material(self,source,mode)

    def reset_material(self,target='shape'):
        from .material import reset_material
        return reset_material(self,target)

    def scale_uv(self,index,u,v):
        from .uv import scale_uv
        return scale_uv(self,index,u,v)

    def rotate_uv(self,index,angle):
        from .uv import rotate_uv
        return rotate_uv(self,index,angle)

    def translate_uv(self,index,u,v):
        from .uv import translate_uv
        return translate_uv(self,index,u,v)

    def transform_uv(self,index,matrix,offset=(0.,0.)):
        from .uv import transform_uv
        return transform_uv(self,index,matrix,offset)

    def copy_uv(self,source,destination):
        from .uv import copy_uv
        return copy_uv(self,source,destination)

    def delete_uv(self,index):
        from .uv import delete_uv
        return delete_uv(self,index)

    def normalize_uv(self,index,mode='uv',kind='collectiveAllFaces'):
        from .uv_normalize import normalize_uv
        return normalize_uv(self,index,mode,kind)

    def is_instanced(self):
        return (self.asset is not None and self.geometry.unit_vertices is self.asset.geometry.unit_vertices
                and self.geometry.fields is self.asset.geometry.fields
                and self.geometry.reference_size==self.asset.geometry.reference_size)

    def comp(self,component,*branches,alignment='zUp'):
        from .channels import additional_channels
        if component not in ('f','g','m') and additional_channels(self.geometry):
            raise NotImplementedError('Additional vertex channels in wire/hole components remain pending')
        from .components import split_components
        from .uv import inherit_primary
        return tuple(replace(inherit_primary(child,self),material=self.material,textures=self.textures,projections=self.projections) for child in split_components(self,component,branches,alignment))

    def split(self,axis,*parts,repeat=False,adjust=True,cut_material=None,cut_group=0,max_parts=10000):
        from .channels import additional_channels
        if additional_channels(self.geometry):raise NotImplementedError('Splitting additional vertex channels remains pending')
        from .split import split
        from .uv import inherit_primary
        return tuple(inherit_primary(child,self) for child in split(self,axis,parts,repeat,adjust,cut_material,cut_group,max_parts))

    def split_area(self,axis,*parts,repeat=False,adjust=True,max_parts=10000):
        from .channels import additional_channels
        if additional_channels(self.geometry):raise NotImplementedError('Area splitting additional vertex channels remains pending')
        from .area_split import split_area
        from .uv import inherit_primary
        return tuple(inherit_primary(child,self) for child in split_area(self,axis,parts,repeat,adjust,max_parts))

    def with_metadata(self,group_names=(),material_defs=()):
        from .metadata import materials, named_groups
        return replace(self,geometry=replace(self.geometry,group_names=named_groups(group_names),material_defs=materials(material_defs)))

    def group_names(self):
        from .group_components import names
        return names(self,'g')

    def material_names(self):
        from .group_components import names
        return names(self,'m')

    def t(self,x,y,z):return replace(self,scope=self.scope.t(x,y,z))

    def r(self,x,y,z,centre='scopeOrigin'):return replace(self,scope=self.scope.r(x,y,z,centre))

    def rotate_scope(self,x,y,z):
        from .scope_geometry import rotate_scope
        return rotate_scope(self,x,y,z)

    def align_scope_to_geometry_bbox(self,selector='xy'):
        from .scope_bbox import align_scope_to_geometry_bbox
        return align_scope_to_geometry_bbox(self,selector)

    def s(self,x,y,z):return replace(self,scope=self.scope.s(x,y,z))

    def translate(self,mode,coordinates,x,y,z):
        return replace(self,scope=self.scope.translate(mode,coordinates,x,y,z))
