mod constants;

use std::{error::Error, io, path::Path};

use image::{ImageReader, RgbImage};
use oar_ocr::prelude::*;
use serde::Serialize;

use constants::{MAX_DIMENSION, MAX_PIXELS, OVERLAP, TILE_HEIGHT};

#[derive(Serialize)]
struct Line {
    text: String,
    confidence: f32,
}

fn read_image(path: &Path) -> Result<RgbImage, Box<dyn Error>> {
    let (width, height) = ImageReader::open(path)?
        .with_guessed_format()?
        .into_dimensions()?;
    if width == 0
        || height == 0
        || width > MAX_DIMENSION
        || height > MAX_DIMENSION
        || u64::from(width) * u64::from(height) > MAX_PIXELS
    {
        return Err("patch image exceeds dimension limits".into());
    }
    let image = ImageReader::open(path)?.with_guessed_format()?.decode()?;
    Ok(image.into_rgb8())
}

fn starts(height: u32) -> impl Iterator<Item = u32> {
    std::iter::successors(Some(0_u32), move |top| {
        (top.saturating_add(TILE_HEIGHT) < height).then(|| top + TILE_HEIGHT - OVERLAP)
    })
}

fn main() -> Result<(), Box<dyn Error>> {
    let paths: Vec<_> = std::env::args_os().skip(1).collect();
    if paths.is_empty() {
        return Err("provide at least one local patch image".into());
    }
    let engine = OAROCRBuilder::pp_ocrv6(PpOcrV6Size::Small).build()?;
    let mut lines = Vec::new();
    for path in paths {
        let image = read_image(Path::new(&path))?;
        for top in starts(image.height()) {
            let tile_height = TILE_HEIGHT.min(image.height() - top);
            let tile =
                image::imageops::crop_imm(&image, 0, top, image.width(), tile_height).to_image();
            for page in engine.predict(vec![tile])? {
                for region in page.text_regions {
                    if let Some((text, confidence)) = region.text_with_confidence() {
                        lines.push(Line {
                            text: text.to_owned(),
                            confidence,
                        });
                    }
                }
            }
        }
    }
    serde_json::to_writer(io::stdout().lock(), &lines)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{OVERLAP, TILE_HEIGHT, starts};

    #[test]
    fn tall_image_tiles_cover_the_tail_with_overlap() {
        assert_eq!(
            starts(TILE_HEIGHT + 1).collect::<Vec<_>>(),
            [0, TILE_HEIGHT - OVERLAP]
        );
    }
}
